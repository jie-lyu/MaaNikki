"""Developer probe for the game's Android client in an emulator, driven through MaaFramework's AdbController.

Never imported by the agent or the client; it exists to survey what the emulator route can do
(docs/android-support-plan.md). Every input it sends is appended to an input log (JSON lines,
default .build/android/input-log.jsonl) with the time, the command, its arguments and a required
--purpose. Before an input it checks that the game's activity is the focused window and refuses
otherwise. That narrows, but cannot rule out, input reaching something else: focus can change between
the check and the dispatch, and a touchable overlay can take a tap while the game keeps focus.

    python -I scripts/android/probe.py info
    python -I scripts/android/probe.py capture --out DIR [--count N] [--raw]
    python -I scripts/android/probe.py tap X Y --purpose TEXT [--hold MS] [--after DIR]
    python -I scripts/android/probe.py swipe X1 Y1 X2 Y2 --duration MS --purpose TEXT
    python -I scripts/android/probe.py gesture FILE.json --purpose TEXT
    python -I scripts/android/probe.py key KEYCODE --purpose TEXT
    python -I scripts/android/probe.py text STRING --purpose TEXT
    python -I scripts/android/probe.py hudtap menu|shop|monthly|calendar|dress|camera --purpose TEXT --out DIR
                                       [--after-ms MS]
    python -I scripts/android/probe.py pagetap --title TITLE (--back | --text LABEL [--roi x,y,w,h] | --node NODE)
                                               --purpose TEXT --out DIR [--after-ms MS]
    python -I scripts/android/probe.py layertap (--dig-confirm | --realm-cancel | --realm-overflow | --reward [--point X,Y]) --purpose TEXT --out DIR
                                                [--after-ms MS]
    python -I scripts/android/probe.py shell NAME [--grep REGEX]   (fixed read-only diagnostics)
    python -I scripts/android/probe.py reco NODE [NODE ...] (--frame PNG | --live) [--any-roi]
    python -I scripts/android/probe.py reco-all --frame PNG [--filter REGEX] [--any-roi] [--json OUT]
    python -I scripts/android/probe.py steps FILE.json --purpose TEXT
    python -I scripts/android/probe.py bgcheck --out FILE.jsonl --purpose TEXT [--samples N --interval S]
    python -I scripts/android/probe.py fix --map ID --hint X Y (--frame PNG ... | --live)   (no input)

`tap`, `swipe`, `key`, `text` and `steps`/`gesture` send what the caller gives at the caller's coordinates, with no
frame decision; they are not used in surveys. `hudtap`, `pagetap` and `layertap` send one tap only under the agent's
rules (guarded_tap): decided on a current frame and confirmed on a fresh one (the agent's screen reading,
exposed-control check and target tolerance), no forbidden word within the guard's margin on either, focus checked,
nothing held on the device before, every contact released in a finally, and the lift confirmed by the device
(`dumpsys input`: nothing held and this tap's own injected UP), sent no later than CONFIRM_DEADLINE_S after the
confirming capture was requested, the touch marker on disk from before the tap until its lift is confirmed; they
hold the emulator's device lock (the runner's and the client's) and save the frames they decided on. `bgcheck` opens
and closes 奇想日历 through the same guarded taps (hudtap calendar, then pagetap on the 奇想日历 back arrow) and stops
at the first refusal. SIGTERM is handled as an interrupt (Terminated): the release and recovery paths run for it.

Coordinates are in the agent's frame, whose short side is 720 (1280x720 on a 16:9 device; the controller scales
them to the device) unless
--raw is given, in which case they are device pixels of the raw frame. Common options: --adb PATH,
--serial ADDR, --input maatouch|minitouch|adbshell (default maatouch), --screencap
netcat|gzip|encode|encode-pull (default netcat), --log PATH.

A gesture or steps file is a JSON list of steps, run in order on one connection:

    {"down": [X, Y], "contact": 0}      touch down
    {"move": [X, Y], "contact": 0}      move a held contact
    {"up": 0}                           lift a contact
    {"drag": [X1, Y1, X2, Y2], "ms": 300, "contact": 0, "steps": 10}   down, interpolated moves, stays held
    {"tap": [X, Y], "contact": 1, "hold": 60}
    {"swipe": [X1, Y1, X2, Y2], "ms": 300}
    {"key": KEYCODE}
    {"text": "..."}
    {"input": "gamepad keyevent KEYCODE_BUTTON_A"}   one `adb shell input` key event or joystick axis
    {"wait": MS}
    {"capture": "NAME"}                 save a 720p frame as NAME.png under --out
    {"reco": ["NODE", ...]}             recognize on a fresh frame, printed and kept in the report

Contacts still held when the file ends, or when any step fails or raises, are lifted. `reco`
loads resource/ and resource_android/ as the Android client does (a steps file's `reco` and `reco-all`: resource/
only; pipeline, images, OCR model) and registers the agent's custom
recognitions (nikki.ui_template, nikki.crown_ready) with their analyze unwrapped from the agent's task-session
guard. A result describes the node's own definition on these pixels; it skips what the agent adds around it
(pause and recapture, frame-size checks, runtime pipeline overrides some tasks apply, and the Python-side
matching of the MaaNikki_Asset_* entries, which GameUI.asset_boxes does with caller-specific methods and
thresholds). --any-roi re-runs a missed node with its ROI widened to the whole frame (not And/Or nodes, and not custom nodes
without an explicit roi). A widened hit is only a
candidate: it can be the same element moved, or a different element with the same text or shape (the HUD's
商城 shortcut satisfies the shop page title), so each one needs a look at the frame.
"""
from __future__ import annotations

import argparse
import contextlib
import dataclasses
import datetime as dt
import json
import math
import os
import re
import signal
import sys
import threading
import time
from pathlib import Path

if str(Path(__file__).resolve().parent) not in sys.path:  # the tool modules beside it (tool_runtime), also under -I
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from tool_runtime import (  # noqa: E402 (re-exported: every name below was defined here before stage 9)
    ROOT, AGENT, RESOURCE, ANDROID_RESOURCE, DEFAULT_LOG, DEFAULT_ADB, DEFAULT_SERIAL, GAME_PACKAGE, FRAME,
    INPUT_METHODS, SCREENCAP_METHODS, ProbeError, DeadlineExpired, JudgeFailed, native_log_off, focused_package,
    MAX_DURATION_MS, DIAGNOSTICS, INPUT_STEP, check_duration, Device,
)
from tool_recognizer import (  # noqa: E402 (re-exported: every name below was defined here before stage 9)
    Recognizer, judged, _find_error, _jsonable, _score, full_roi_override, _short, agent_recognitions,
    read_frame, frame_controller, NATIVE_DESTROYED, destroy_native, recognition_nodes,
)
from probe_geometry import (  # noqa: E402 (re-exported: every name below was defined here before stage 9)
    _overlap, _point_box, _box_distance, _union, _edges, _same_block, _inside,
)
from probe_words import (  # noqa: E402 (re-exported: every name below was defined here before stage 9)
    HUD_TAP_ACTIONS, UID_CORNER_X, UID_CORNER_Y, SURVEY_LABELS, PARADISE_LABEL, PARADISE_PAGE, PARADISE_READ,
    PARADISE_PLACE, PARADISE_ICON, PARADISE_ICON_CHARS, REALM_LABELS, PARADISE_TAB, CROWN_MENU, CROWN_PREFIXED,
    CROWN_LABELS, CROWN_MATCH, CROWN_MATCH_RISE, CROWN_REPORT, CROWN_SUMMIT_TAB, CROWN_AWARD_ICON,
    CROWN_AWARD_CAPTION, CROWN_CAPTION_BELOW, DANGER_CHECKED, RESONANCE_LABEL, EXCHANGE_LABELS, EXCHANGE_SURGE,
    EXCHANGE_SURGE_CLEAR, REALM_DANGER, REALM_GUARD, REALM_INERT, REALM_COST_LABEL, REALM_COST, REALM_COST_OFFSET,
    REALM_COST_SIZE, REALM_COST_SLACK, REALM_COST_SIZE_SLACK, REALM_CONFIRM_CLEAR, DIALOG_BUTTON, TRIAL_TITLE,
    TRIAL_LINE, TRIAL_CANCEL, TRIAL_COMMIT, TRIAL_ROWS, TRIAL_TOLERANCE, TRIAL_OTHER, TRIAL_BADGE, TRIAL_COST,
    TRIAL_COST_PLACE, DIG_PAGE_TITLE, BLESS_PAGE_TITLE, MONSTER_PAGE_TITLE, SURVEY_NODES, SURVEY_MODALS,
    DIG_HARVEST_ALL, DIG_GATHER_CONFIRM, DIG_AGAIN, DIG_CHOICE_TEXT, CHOICE_TITLE_TEXT, CHOICE_TITLE_BOX,
    CHOICE_CONFIRM_BOX, CHOICE_AGAIN_BOX, CHOICE_PLACE_TOLERANCE, SURVEY_OCR_BASE, SURVEY_OCR,
    HARVEST_ICON_FROM_LABEL, HARVEST_ICON_HALF, HARVEST_POINT_REGION, CHOICE_ROW_DY, CHOICE_AGAIN_CLEAR,
    OWN_ROW_EDGE, DISMISS_POINT_TOLERANCE, PATCH_HALF, PATCH_CANNY, PATCH_MAX_STD, PATCH_MAX_EDGES, UID_REGIONS,
    DIG_GUARD, SHOP_GUARD, RELEASE_READS, RELEASE_PAUSE_S, GUARD_UNCHECKED, ATTEMPTS_FILE, STATUS_REFUSED,
    STATUS_UNCONFIRMED, STATUS_NO_AFTER_FRAME, CONFIRM_DEADLINE_S, PROBE_CONTACT, LOOKBOOK_LIKE,
)
from probe_layers import (  # noqa: E402 (re-exported: every name below was defined here before stage 9)
    _android, guard_label, frame_rows, danger_near, near_uid_corner, survey_recognize, _ocr_boxes, own_row,
    _other_word_near, foreign_layer, _at_place, dig_choice, _trial_at, realm_cancel, realm_overflow, signin_row,
    DETAIL_CLOSE_PLACE, detail_close, photo_back, dismiss_points, reward_point_problem, patch_plain, text_near,
    reward_blank, ocr_rects, in_uid_corner,
)
from probe_survey import (  # noqa: E402 (re-exported: every name below was defined here before stage 9)
    TapRefused, survey_check, like_check, like_numbers, resonance_check, exchange_check, realm_check, crown_check,
    crown_icon_check, crown_icon_aim, crown_aim, cost_row_at, without_cost_row, dig_guard, back_check, harvest_aim,
    harvest_check, JIHUA_PROMPT, jihua_prompt, JIHUA_STATION_TITLE, JIHUA_STATION_TITLE_BOX, JIHUA_STATION_LABELS,
    JIHUA_MATERIALS, JIHUA_GRID, JIHUA_ICON_SCALES, JIHUA_ICON_MIN, jihua_icon, JIHUA_BOX, JIHUA_BOX_CLOSE,
    JIHUA_STATION_BACK, jihua_station_back, jihua_box_close, jihua_material, jihua_final, jihua_station_label,
    CROWN_LIST_TITLE, CROWN_LIST_PLACE, CROWN_X_CLEAR, CROWN_X_POINT, CROWN_X_BOX, CROWN_X_BRIGHT, CROWN_X_MIN,
    crown_x, crown_list,
)
from probe_window import (  # noqa: E402 (re-exported: every name below was defined here before stage 9)
    HUD_CHECK, CALENDAR_LABEL_WINDOWS, hud_state, EMULATOR_OWNERS, _quartz, _window_rows, COVERING_LAYERS,
    _is_emulator_window, mac_window_state, covered_fraction, frame_change,
)
from probe_taps import (  # noqa: E402 (re-exported: every name below was defined here before stage 9)
    TOUCH_MARKER, touch_reading, adb_touch_reading, touch_free, require_free_before_connecting, lift_confirmed,
    Terminated, _raise_terminated, terminate_as_interrupt, deferred_interrupts, settle_contact, _marker_text,
    reserve_touch_marker, clear_touch_marker, write_touch_marker, check_touch_marker, parse_roi, paradise_label,
    PARADISE_GUARD_RECTS, paradise_forbidden_near, find_label, HudTap, PageTap, LayerTap,
)


# ---------------------------------------------------------------- input log


class InputLog:
    """Append-only JSON lines: one record per input sent (or refused) with its purpose."""

    def __init__(self, path: Path, purpose: str | None):
        self.path = Path(path)
        self.purpose = purpose

    def write(self, command: str, args, ok: bool | None, **extra) -> dict:
        record = {"time": dt.datetime.now().astimezone().isoformat(timespec="milliseconds"),
                  "command": command, "args": args, "ok": ok, "purpose": self.purpose, **extra}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        return record


def connect(args):
    from maa.controller import AdbController
    from maa.tasker import Tasker

    native_log_off(Tasker)
    controller = AdbController(args.adb, args.serial, screencap_methods=SCREENCAP_METHODS[args.screencap],
                               input_methods=INPUT_METHODS[args.input], config={})
    if getattr(args, "raw", False):
        controller.set_screenshot_use_raw_size(True)
    else:
        controller.set_screenshot_target_short_side(FRAME[1])
    started = time.perf_counter()
    if not controller.post_connection().wait().succeeded:
        raise ProbeError(f"AdbController could not connect to {args.serial} with input={args.input} "
                         f"screencap={args.screencap} (no framework log on Android: risk 162)")
    connect_ms = (time.perf_counter() - started) * 1000
    # The core learns the frame size, which it needs to scale touch coordinates, from the first capture;
    # before that a click logs "Invalid image target size". Capture once so every input is scaled the same way.
    # A failed first capture leaves the scale unknown, and the core then sends touches to (0, 0).
    if not controller.post_screencap().wait().succeeded:
        raise ProbeError("the first capture after connecting failed; no input is sent without a known frame size")
    width, height = controller.resolution
    if width <= 0 or height <= 0:
        raise ProbeError(f"the device resolution is unknown ({width}x{height}); no input is sent")
    if width <= height or abs(width * 9 - height * 16) > 16:  # the resources and coordinates assume 16:9 landscape
        raise ProbeError(f"the device reports {width}x{height}, not 16:9 landscape; no input is sent")
    log = InputLog(Path(args.log), getattr(args, "purpose", None))
    device = Device(controller, log)
    device.connect_ms, device.serial = connect_ms, args.serial
    return device


# ---------------------------------------------------------------- recognition


def _replay_module():
    """scripts/android/replay.py, sharing this module with it also when probe.py runs as a script (-I leaves the
    script's folder off sys.path)."""
    sys.modules.setdefault("probe", sys.modules[__name__])
    here = str(Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.insert(0, here)
    import replay
    return replay


# ---------------------------------------------------------------- steps


def run_steps(device: Device, steps: list, *, out: Path | None, recognizer=None) -> list[dict]:
    """Run a gesture/steps list on one connection; held contacts are lifted whatever happens."""
    report = []
    try:
        for index, step in enumerate(steps):
            if not isinstance(step, dict) or len(step.keys() - {"contact", "ms", "steps", "hold", "note"}) != 1:
                raise ProbeError(f"step {index} is not one action: {step!r}")
            contact = int(step.get("contact", 0))
            entry = {"step": index, **step}
            started = time.perf_counter()
            if "wait" in step:
                time.sleep(check_duration(step["wait"]) / 1000)
                ok = True
            elif "capture" in step:
                frame = device.capture()
                ok = frame is not None
                if ok and out is not None:
                    out.mkdir(parents=True, exist_ok=True)
                    write_image(out / f"{step['capture']}.png", frame)
            elif "reco" in step:
                if recognizer is None:
                    raise ProbeError("reco step without a recognizer")
                entry["results"] = recognizer.run_many(list(step["reco"]))
                # A capture or recognition error is not a miss: stop before any later input relies on it.
                ok = not any(isinstance(r.get("detail"), dict) and r["detail"].get("error") or r.get("error")
                             for r in entry["results"])
            else:
                ok = _input_step(device, step, contact)
            entry["ok"] = ok
            entry["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 1)
            report.append(entry)
            print(json.dumps(entry, ensure_ascii=False, default=_jsonable), flush=True)
            if not ok:
                raise ProbeError(f"step {index} failed: {step!r}")
    finally:
        failed = device.release_all()
        if failed:
            print(f"ERROR: could not lift contacts {failed}; check the device before sending more input",
                  file=sys.stderr, flush=True)
    if failed:
        raise ProbeError(f"contacts {failed} may still be held on the device")
    return report


def _input_step(device: Device, step: dict, contact: int) -> bool:
    if "down" in step:
        return device.down(*step["down"], contact)
    if "move" in step:
        return device.move(*step["move"], contact)
    if "up" in step:
        if int(step["up"]) not in device.held:
            raise ProbeError(f"up on contact {step['up']}, which this run has not put down")
        return device.up(int(step["up"]))
    if "drag" in step:
        return device.drag(*step["drag"], int(step.get("ms", 300)), contact, int(step.get("steps", 10)))
    if "tap" in step:
        return device.tap(*step["tap"], contact, int(step.get("hold", 0)))
    if "swipe" in step:
        return device.swipe(*step["swipe"], int(step.get("ms", 300)), contact)
    if "key" in step:
        return device.key(int(step["key"]))
    if "text" in step:
        return device.text(str(step["text"]))
    if "input" in step:
        return device.shell_input(str(step["input"]))
    raise ProbeError(f"unknown step {step!r}")


def load_steps(path: Path) -> list:
    steps = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(steps, list):
        raise ProbeError(f"{path} is not a JSON list of steps")
    return steps


# ---------------------------------------------------------------- background check

CALENDAR_TITLE = "奇想日历"  # the calendar page's title (android.daily.CALENDAR)
BGCHECK_AFTER_MS = 1500  # the wait after each guarded tap before its after frame (and before the next decision)


def background_sample(device: Device, recognizer, frames: Path | None = None) -> dict:
    """One measurement: a device touch reading (nothing held, else nothing is captured and input stops), window state,
    frame freshness, and (from the HUD only) a harmless input with an unambiguous result: open 奇想日历 by its shortcut
    and close it by its back arrow, each as one guarded tap (guarded_attempt: hudtap's and pagetap's rules, two
    frames, the exposed-control check, the forbidden-word guard, the device-confirmed lift; their frames and records
    under ``frames``). A refusal or an unconfirmed tap stops input (``stop``), never followed by a raw tap. The quit
    dialog, wherever it is seen, gets no tap: input stops and the frame it was seen on is saved. A failed sampling
    capture stops input too. Whenever input was attempted, the window state is recorded again afterwards."""
    sample = {"time": dt.datetime.now().astimezone().isoformat(timespec="seconds"), "window": mac_window_state()}
    why = touch_free(touch_reading(device))
    if why:
        return {**sample, "touch": why, "input": "nothing captured or sent", "stop": True}
    started = time.perf_counter()
    first = device.capture()
    first_ms = (time.perf_counter() - started) * 1000
    time.sleep(1)
    started = time.perf_counter()
    second = device.capture()
    sample["capture_ms"] = [round(first_ms), round((time.perf_counter() - started) * 1000)]
    if first is None or second is None:
        return {**sample, "capture": "failed", "stop": True}
    # A stale frame repeats pixel for pixel; a live scene with motion (water, foliage) does not. A static scene would
    # also repeat, so a zero here is a question, not proof of staleness.
    sample["change_1s"] = round(frame_change(first, second), 2)
    try:
        _sample_input(device, recognizer, sample, frames)
    except ProbeError as error:  # e.g. focus left the game after an input: keep what was done, stop sending
        sample.update(error=str(error), stop=True)
    finally:
        if "tap_ok" in sample:
            sample["window_after"] = mac_window_state()
    return sample


def _attempt_summary(status: int, record: dict) -> dict:
    return {"status": status, "outcome": record.get("outcome"), "screens": record.get("screens"),
            "point": record.get("point"), "touch": record.get("touch")}


def _stop_on_state(recognizer, state: dict, sample: dict, frames: Path | None, when: str) -> bool:
    """True (and ``stop``, with the frame it was read on saved) when ``state`` shows the quit dialog or its guard
    could not be evaluated: no tap there, not even 取消."""
    if "guard_error" not in state and not state["quit_dialog"]:
        return False
    what = "quit_dialog" if state["quit_dialog"] else "quit_guard_error"
    name = save_frame(frames, f"{dt.datetime.now().strftime('%Y%m%d-%H%M%S-%f')[:-3]}-bgcheck-{when}-{what}",
                      getattr(recognizer, "last_frame", None)) if frames is not None else None
    sample.update(input=("the quit dialog is showing" if state["quit_dialog"] else
                         "the quit-dialog guard could not be evaluated") + "; nothing sent", stop=True,
                  stop_frame=name)
    return True


def _sample_input(device: Device, recognizer, sample: dict, frames: Path | None) -> None:
    if frames is not None:
        Path(frames).mkdir(parents=True, exist_ok=True)
    state = hud_state(recognizer)
    sample.update(hud=state["hud"], quit_dialog=state["quit_dialog"])
    if _stop_on_state(recognizer, state, sample, frames, "before"):
        return
    if not state["hud"] or "calendar_icon" not in state:
        sample["input"] = "skipped: the open-world HUD or its 奇想日历 shortcut is not showing"
        return
    if frames is None:
        raise ProbeError("no frames directory for the guarded taps")
    status, record = guarded_attempt(device, recognizer, HudTap("calendar"), out=frames, after_ms=BGCHECK_AFTER_MS)
    sample["open"] = _attempt_summary(status, record)
    if status == STATUS_REFUSED:
        sample.update(input="the guarded 奇想日历 tap refused; nothing sent", stop=True)
        return
    sample["tap_ok"] = status == 0
    if not sample["tap_ok"]:
        sample.update(input="the 奇想日历 tap, its lift or its after frame was not confirmed; nothing else sent",
                      stop=True)
        return
    status, record = guarded_attempt(device, recognizer, PageTap(CALENDAR_TITLE, True, None), out=frames,
                                     after_ms=BGCHECK_AFTER_MS)
    sample["close"] = _attempt_summary(status, record)
    sample["calendar_opened"] = bool((record.get("title_match") or [False])[0])
    if status == STATUS_REFUSED:
        sample.update(input="the guarded back-arrow tap on 奇想日历 refused; nothing else sent", stop=True)
        return
    sample["back_ok"] = status == 0
    if not sample["back_ok"]:
        sample.update(input="the back-arrow tap, its lift or its after frame was not confirmed; nothing else sent",
                      stop=True)
        return
    after = hud_state(recognizer)
    sample.update(hud_after=after["hud"], quit_dialog_after=after["quit_dialog"])
    _stop_on_state(recognizer, after, sample, frames, "after")


# ---------------------------------------------------------------- commands


def cmd_info(args) -> int:
    device = connect(args)
    info = {"connect_ms": round(device.connect_ms), "controller": device.controller.info,
            "resolution": list(device.controller.resolution), "focused": focused_package(device.shell)}
    for key, command in (("android", "getprop ro.build.version.release"), ("sdk", "getprop ro.build.version.sdk"),
                         ("abi", "getprop ro.product.cpu.abi"), ("wm_size", "wm size"),
                         ("density", "wm density"), ("rotation", "dumpsys input | grep -m1 -i 'orientation'")):
        info[key] = (device.shell(command) or "").strip()
    print(json.dumps(info, ensure_ascii=False, indent=1, default=str))
    return 0


def cmd_capture(args) -> int:
    device = connect(args)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    timings = []
    for index in range(args.count):
        started = time.perf_counter()
        frame = device.capture()
        timings.append(round((time.perf_counter() - started) * 1000, 1))
        if frame is None:
            raise ProbeError(f"capture {index} failed")
        name = f"{args.prefix}{'raw' if args.raw else '720'}-{index:02d}.png"
        write_image(out / name, frame)
        if args.interval:
            time.sleep(args.interval / 1000)
    print(json.dumps({"connect_ms": round(device.connect_ms), "shape": list(frame.shape),
                      "capture_ms": timings}, ensure_ascii=False))
    return 0


def _with_after(device: Device, args, action) -> int:
    try:
        ok = action()
    finally:
        failed = device.release_all()
    if failed:
        print(f"ERROR: could not lift contacts {failed}; check the device before sending more input", file=sys.stderr)
        ok = False
    if args.after:
        time.sleep(args.after_ms / 1000)
        frame = device.capture()
        if frame is not None:
            out = Path(args.after)
            out.mkdir(parents=True, exist_ok=True)
            name = f"after-{dt.datetime.now().strftime('%H%M%S-%f')[:-3]}.png"
            write_image(out / name, frame)
            print(f"after frame: {out / name}")
    print(json.dumps({"ok": ok}))
    return 0 if ok else 1


def cmd_tap(args) -> int:
    device = connect(args)
    return _with_after(device, args, lambda: device.tap(args.x, args.y, args.contact, args.hold))


def cmd_swipe(args) -> int:
    device = connect(args)
    return _with_after(device, args, lambda: device.swipe(args.x1, args.y1, args.x2, args.y2, args.duration))


def cmd_key(args) -> int:
    device = connect(args)
    return _with_after(device, args, lambda: device.key(args.keycode))


def cmd_text(args) -> int:
    device = connect(args)
    return _with_after(device, args, lambda: device.text(args.value))


# ---------------------------------------------------------------- guarded taps (hudtap, pagetap)


def write_image(path: Path, frame) -> bool:
    """Encode ``frame`` by ``path``'s suffix and write the bytes with Python's file API: cv2.imwrite opens the path
    with the C library's narrow-character API, which on Windows cannot open a path holding non-ASCII characters
    (it then returns False and writes nothing). True when written."""
    import cv2

    ok, encoded = cv2.imencode(Path(path).suffix or ".png", frame)
    if not ok:
        return False
    Path(path).write_bytes(encoded.tobytes())
    return True


def save_frame(out: Path, name: str, frame) -> str | None:
    """Write ``frame`` as ``out``/``name``.png; its file name, or None when there is no frame or it was not written."""
    if frame is None:
        return None
    path = out / f"{name}.png"
    try:
        written = write_image(path, frame)
    except Exception:  # noqa: BLE001 - any failure is a missing frame
        written = False
    return path.name if written else None


def guarded_tap(device: Device, recognizer, args, spec) -> int:
    """The exit status of one guarded_attempt with --out and --after-ms."""
    return guarded_attempt(device, recognizer, spec, out=Path(args.out), after_ms=args.after_ms)[0]


def guarded_attempt(device: Device, recognizer, spec, *, out: Path, after_ms: int) -> tuple[int, dict]:
    """One tap decided and confirmed by ``spec`` (HudTap, PageTap) under the agent's rules, sent only when every check
    passes; returns the status (0 tapped and lift confirmed, STATUS_REFUSED nothing sent, STATUS_UNCONFIRMED sent but
    the tap failed or its lift was not confirmed, STATUS_NO_AFTER_FRAME confirmed but no after frame) and the attempt's
    record. The purpose is the input log's.

    In order: a device touch reading (nothing held, a valid boot id); focus; the deciding frame (spec.decide, guard
    clear, saved); a reading; focus; a fresh confirming frame (spec.confirm, guard clear, saved); a reading (the
    baseline). Every reading must show the first reading's boot id and latest event: no input reached the device while
    the frames were captured and decided on. Then one tap at touch_point(confirmed target) through Device.tap (focus
    checked, intent logged, then CONFIRM_DEADLINE_S since the confirming capture was requested checked right before
    post_click; TOUCH_MARKER created before the tap, removed only after the device showed its lift).
    Once the tap may have reached the device, settle_contact runs in ``finally`` (also on an exception or an
    interrupt): release_all, the device must show nothing held and an injected UP newer than the baseline, else one
    explicit UP and read again, else the touch marker. Only after a confirmed lift, after ``after_ms``, the after
    frame. The frames are saved under ``out`` and one JSON line per attempt is appended to ``out``/attempts.jsonl
    (kinds, the target, guard labels, touch states, outcome; no OCR text, no event times)."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    now = dt.datetime.now().astimezone()
    stamp = f"{now.strftime('%Y%m%d-%H%M%S-%f')[:-3]}-{spec.command}"
    record = {"time": now.isoformat(timespec="milliseconds"), "command": spec.command, "args": spec.args(),
              "purpose": device.log.purpose, "screens": [], "guard": [], "target": None, "point": None, "touch": {},
              "frames": {}, "outcome": None}
    readings = {}

    def free(stage):
        snapshot = touch_reading(device)
        record["touch"][stage] = snapshot.state if snapshot is not None else None
        why = touch_free(snapshot)
        if why:
            raise TapRefused(why, stage)
        first = readings.get("before_decide")
        if first is not None and (snapshot.boot_id != first.boot_id or snapshot.latest != first.latest):
            raise TapRefused("the device dispatched input (or restarted) while the frames were decided on", stage)
        readings[stage] = snapshot
        return snapshot

    def frame(stage, judge):
        device.check_foreground(spec.command, record["args"])  # a refusal is logged by the device
        recognizer.last_frame = None  # a failed capture must not save an earlier frame as this one
        try:
            # The judge also gets the captured image (set before it runs), for checks by colour (redeem.quiet).
            result = recognizer.on_one_frame(lambda recognize: judge(recognize, recognizer.last_frame))
        finally:
            name = save_frame(out, f"{stamp}-{stage}", recognizer.last_frame)
            if name:
                record["frames"][stage] = name
        record["screens"].append(result.get("kind"))
        if "patch" in result:  # layertap --reward's pixel check: two numbers per frame
            record.setdefault("patch", []).append(result["patch"])
        if "title_match" in result:
            record.setdefault("title_match", []).append(result["title_match"])
        if "like" in result:  # the like's votes left and the first card's count on each frame (numbers only)
            record.setdefault("like", []).append(result["like"])
        if result.get("refused"):
            detail = result.get("detail")
            raise TapRefused(result["refused"] + (f" ({detail})" if detail else ""), stage)
        record["guard"].append(result["guard"])
        if result["guard"]:
            raise TapRefused(f"a forbidden word ({result['guard']}) lies within the guard margin", stage)
        if not name:
            raise TapRefused("the frame could not be saved", stage)
        return result

    m = _android()
    status, sent, settled = STATUS_REFUSED, False, None
    try:
        free("before_decide")
        decided = frame("decide", spec.decide)
        record["target"] = decided["target"]
        free("before_confirm")
        # The decision's deadline runs from before the confirming capture is even requested (a capture delivered
        # late cannot extend it) and goes with the tap to Device.tap, which refuses to post after it.
        requested = time.monotonic()
        not_after = requested + CONFIRM_DEADLINE_S
        confirmed = frame("confirm", lambda recognize, image: spec.confirm(recognize, decided, image))
        baseline = free("before_tap")
        point = [int(v) for v in m.touch_point(list(confirmed["target"]))]
        record["point"] = point
        dispatches, tapped, reserved = device.dispatches, False, False
        try:
            # As the agent's touch marker: on disk before anything is sent, removed only once the device has shown
            # this tap's lift (settle_contact); an interruption or a kill in between leaves it, and every later probe
            # input refuses until the device is checked.
            reserved = reserve_touch_marker(device)
            if not reserved:
                raise ProbeError("the touch marker could not be written before the tap")
            tapped = device.tap(point[0], point[1], PROBE_CONTACT, not_after=not_after)
        except ProbeError as error:  # the marker, the final focus query or the deadline, before anything was posted
            if device.dispatches != dispatches:
                raise
            record["confirm_to_send_ms"] = round((time.monotonic() - requested) * 1000)
            raise TapRefused(str(error), "deadline" if isinstance(error, DeadlineExpired) else "tap") from None
        finally:
            sent = device.dispatches != dispatches
            if sent:
                record["confirm_to_send_ms"] = round((device.dispatched_at - requested) * 1000)
                settled = settle_contact(device, baseline)
                interruption = settled.pop("_interruption", None)
                record["touch"].update(settled)
                if interruption is not None:  # the recovery is done; the stop goes on
                    raise interruption
            elif reserved:  # nothing reached the device
                clear_touch_marker()
        if not tapped or not settled["released_after"]:
            status = STATUS_UNCONFIRMED
            record["outcome"] = "sent: " + ("the tap failed; " if not tapped else "") + \
                ("lift confirmed by the device" if settled["released_after"] else
                 "the device did not show this tap's lift" + (" (touch marker written)" if settled.get("marker")
                                                              else " (touch marker NOT written)"))
        else:
            time.sleep(after_ms / 1000)
            name = save_frame(out, f"{stamp}-after", device.capture())
            if name:
                record["frames"]["after"] = name
                status, record["outcome"] = 0, "tapped; lift confirmed by the device" + (
                    " after an explicit UP" if settled["explicit_up"] else "")
            else:
                status, record["outcome"] = STATUS_NO_AFTER_FRAME, \
                    "tapped; lift confirmed by the device; after frame missing"
    except TapRefused as error:
        record.update(outcome=f"refused at {error.stage}: {error}", refused_at=error.stage)
        if not record["frames"]:
            record["frames_note"] = "no frame: refused before any capture or the capture failed"
    except ProbeError as error:  # focus, or the recognizer failed (JudgeFailed names only its kind)
        if sent:
            raise
        record["outcome"] = f"refused: {error}"
    finally:
        if record["outcome"] is None:
            lifted = bool(settled and settled["released_after"])
            record["outcome"] = "interrupted" + ((" after sending: lift " + ("confirmed" if lifted else "not confirmed"))
                                                 if sent else "; nothing sent")
            status = STATUS_UNCONFIRMED if sent else STATUS_REFUSED
        if status == STATUS_REFUSED:
            device.log.write(spec.command, record["args"], False, refused=record["outcome"])
        else:
            device.log.write(spec.command, record["args"], status == 0, point=record["point"], outcome=record["outcome"],
                             touch=record["touch"])
        with (out / ATTEMPTS_FILE).open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        print(json.dumps(record, ensure_ascii=False), flush=True)
        if status:
            print(f"error: {record['outcome']}", file=sys.stderr, flush=True)
    return status, record


def _runner_module():
    """scripts/android/runner.py (its device lock), sharing this module with it as _replay_module does."""
    if __name__ in sys.modules:
        sys.modules.setdefault("probe", sys.modules[__name__])
    here = str(Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.insert(0, here)
    import runner
    return runner


def device_lock(serial: str):
    """The emulator's host-wide device lock (runner.take_device_lock, the one the runner and the client take), held
    until the returned handle is closed; ProbeError when another process holds it."""
    runner = _runner_module()
    try:
        return runner.take_device_lock(serial)
    except runner.RunnerError as error:
        raise ProbeError(str(error)) from None


def _guarded_command(args, spec) -> int:
    """Hold the emulator's host-wide device lock (the one the runner and the client take: no guarded tap while either
    drives this emulator), check through adb that nothing is held before connecting (connect() captures), connect, and
    run one guarded tap with one recognizer (both layers, as the client)."""
    if args.raw:
        raise ProbeError(f"{spec.command} decides on the 720p frame the agent's checks assume; drop --raw")
    check_duration(args.after_ms)
    lock = device_lock(args.serial)
    try:
        require_free_before_connecting(args)
        device = connect(args)
        recognizer = Recognizer(device.controller, android_layer=True)
        try:
            return guarded_tap(device, recognizer, args, spec)
        finally:
            recognizer.release()
    finally:
        lock.close()


def _plain_argument(name: str, value: str) -> str:
    if not re.sub(r"\s", "", value or ""):
        raise ProbeError(f"{name} must not be empty")
    if re.search(r"\d{8,}", value):  # nothing UID-shaped reaches the input log or the attempt records
        raise ProbeError(f"{name} must not hold 8 or more digits in a row")
    return value


def cmd_hudtap(args) -> int:
    return _guarded_command(args, HudTap(args.action))


def cmd_pagetap(args) -> int:
    _plain_argument("--title", args.title)
    if args.text is not None:
        _plain_argument("--text", args.text)
    return _guarded_command(args, PageTap(args.title, args.back, args.text, args.roi, args.node))


def cmd_layertap(args) -> int:
    mode = ("dig-confirm" if args.dig_confirm else "realm-cancel" if args.realm_cancel
            else "realm-overflow" if args.realm_overflow else "signin" if args.signin else "detail-close" if args.detail_close
            else "crown-x" if args.crown_x else "photo-back" if args.photo_back
            else "jihua-prompt" if args.jihua_prompt else "jihua-text" if args.jihua_text
            else "jihua-material" if args.jihua_material else "jihua-close" if args.jihua_close
            else "jihua-back" if args.jihua_back else "jihua-final" if args.jihua_final else "reward")
    return _guarded_command(args, LayerTap(mode, args.point, args.jihua_text or args.jihua_material
                                           or args.jihua_final))


def parse_point(text: str) -> list[int]:
    """X,Y on the 1280x720 frame (integers)."""
    try:
        values = [int(part) for part in text.split(",")]
    except ValueError:
        raise argparse.ArgumentTypeError("--point wants X,Y integers") from None
    if len(values) != 2:
        raise argparse.ArgumentTypeError("--point wants two integers X,Y")
    return values


def cmd_shell(args) -> int:
    """One of the fixed read-only DIAGNOSTICS; --grep filters its lines here, not on the device."""
    command = DIAGNOSTICS[args.name]
    pattern = re.compile(args.grep) if args.grep else None
    device = connect(args)
    output = device.shell(command, args.timeout)
    if output is None:
        print("shell command failed", file=sys.stderr)
        return 1
    for line in output.splitlines():
        if pattern is None or pattern.search(line):
            print(line)
    return 0


def cmd_steps(args) -> int:
    steps = load_steps(args.file)
    device = connect(args)
    recognizer = Recognizer(device.controller) if any(isinstance(s, dict) and "reco" in s for s in steps) else None
    report = run_steps(device, steps, out=Path(args.out) if args.out else None, recognizer=recognizer)
    if args.report:
        Path(args.report).write_text(json.dumps(report, ensure_ascii=False, indent=1, default=_jsonable),
                                      encoding="utf-8")
    return 0


def cmd_bgcheck(args) -> int:
    """Sample the emulator window's state over time, with freshness and a harmless input each time (JSON lines).

    Holds the emulator's device lock. Stops, with a failing exit status, when a contact may still be held, a guarded
    tap refused or was not confirmed, an input failed, or the quit dialog showed (never tapped). The guarded taps'
    frames and records go to OUT's folder, under <OUT stem>-frames/."""
    if args.raw:
        raise ProbeError("bgcheck works on the 720p frame its coordinates and checks assume; drop --raw")
    lock = device_lock(args.serial)
    try:
        return _bgcheck(args)
    finally:
        lock.close()


def _bgcheck(args) -> int:
    require_free_before_connecting(args)
    device = connect(args)
    recognizer = Recognizer(device.controller, android_layer=True)  # the guarded taps need both layers
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    frames = out.parent / f"{out.stem}-frames"  # the guarded taps' frames and attempts.jsonl
    status = 0
    try:
        for index in range(args.samples):
            if index:
                time.sleep(args.interval)
            try:
                sample = background_sample(device, recognizer, frames)
            except ProbeError as error:  # e.g. focus left the game: record it and stop sending
                sample = {"time": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
                          "window": mac_window_state(), "error": str(error), "stop": True}
            if device.held:
                sample["held_after_sample"] = sorted(device.held)
            with out.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(sample, ensure_ascii=False, default=_jsonable) + "\n")
            print(json.dumps(sample, ensure_ascii=False, default=_jsonable), flush=True)
            failed_input = sample.get("tap_ok") is False or sample.get("back_ok") is False
            if sample.get("stop") or failed_input or device.held:
                status = 1
                break
    finally:
        failed = device.release_all()
        if failed:
            print(f"ERROR: could not lift contacts {failed}; check the device before sending more input",
                  file=sys.stderr, flush=True)
            status = 2
    return status


UID_SHAPED = re.compile(r"\d{8,}")  # a run of 8 or more digits (any script's): possibly a game UID


def uid_masked(text: str) -> str:
    """``text`` with every run of 8 or more digits replaced by "#": what reco and reco-all print or write carries OCR
    text (rejected candidates and raw details too), and a frame can show the UID."""
    return UID_SHAPED.sub("#", text)


def cmd_reco(args) -> int:
    if args.live:
        controller = connect(args).controller
    else:
        controller = frame_controller(Path(args.frame))
    for result in Recognizer(controller, android_layer=True).run_many(args.nodes, any_roi=args.any_roi):
        print(uid_masked(json.dumps(result, ensure_ascii=False, default=_jsonable)))
    return 0


def cmd_reco_all(args) -> int:
    recognizer = Recognizer(frame_controller(Path(args.frame)))
    results = recognizer.run_many(recognition_nodes(args.filter), any_roi=args.any_roi)
    for result in results:
        if result["hit"] or result.get("widened_hit"):
            print(uid_masked(json.dumps(result, ensure_ascii=False, default=_jsonable)), flush=True)
    summary = {"frame": str(args.frame), "nodes": len(results), "hit": sum(r["hit"] for r in results),
               "widened_hit": sum(bool(r.get("widened_hit")) for r in results)}
    print(uid_masked(json.dumps(summary, ensure_ascii=False)))
    if args.json:
        Path(args.json).write_text(uid_masked(json.dumps({"summary": summary, "results": results}, ensure_ascii=False,
                                                         indent=1, default=_jsonable)), encoding="utf-8")
    return 0


def android_screen(recognize) -> dict:
    """What the Android action table would do on this frame: the screen and, per named action, the tap or the
    refusal. Read-only."""
    if str(AGENT) not in sys.path:
        sys.path.insert(0, str(AGENT))
    from android import actions

    screen = actions.read_screen(recognize)
    plans = {}
    for action in sorted(actions.ACTIONS):
        try:
            plan = actions.plan_tap(action, screen, recognize)
            plans[action] = {"tap": plan.target, "key": plan.key, "completes": plan.completes}
        except actions.ScreenUnrecognised as error:
            plans[action] = {"refused": str(error)}
    return {"screen": screen.kind, "targets": screen.targets, "reason": screen.reason, "plans": plans}


def cmd_screen(args) -> int:
    """Classify frames with the Android action table (resource/ plus resource_android/). Sends no input."""
    def show(name, result):
        print(json.dumps({"frame": str(name), **result}, ensure_ascii=False, default=_jsonable), flush=True)

    if args.live:
        show("live", Recognizer(connect(args).controller, android_layer=True).on_one_frame(android_screen))
        return 0
    replay = _replay_module()  # saved frames: one recognizer for all of them, under the replay's limits
    with replay.Replay() as session:
        for path, result in session.run(args.frame,
                                        lambda recognizer, _path, _image: recognizer.on_one_frame(android_screen)):
            show(path, result)
    return 0


# ---------------------------------------------------------------- fix (phase E movement, read-only)


def _opaque(text: str) -> dict:
    """A quest-tracker row without its OCR text: its length and a short hash (equal hashes: the same text)."""
    import hashlib
    return {"length": len(text), "sha1": hashlib.sha1(text.encode("utf-8")).hexdigest()[:8]}


def cmd_fix(args) -> int:
    """The movement backend's reading of frames (android.minimap, android.move.classify): the minimap fix
    around --hint, the camera yaw, whether the chevron sits at the pivot, and the screen class the walk would act on.
    Sends no input (the device walk is the runner's dev-only MaaNikki_AndroidWalkProbe)."""
    if str(AGENT) not in sys.path:
        sys.path.insert(0, str(AGENT))
    from android import actions, move
    from android.minimap import MinimapReader

    reader = MinimapReader(args.map, RESOURCE)

    def judge(recognizer, name, _image=None):
        verdict = recognizer.on_one_frame(
            lambda recognize: move.classify(actions.read_screen(recognize), recognize, recognizer.last_frame))
        frame = recognizer.last_frame
        fix = reader.fix(frame, tuple(args.hint), args.search)
        print(json.dumps({"frame": str(name), "screen": verdict.kind, "reason": verdict.reason,
                          "tracker": [_opaque(entry) for entry in verdict.regions], "chevron": reader.present(frame),
                          "fix": fix.log(), "from_hint": round(math.dist((fix.x, fix.y), args.hint), 2)},
                         ensure_ascii=False), flush=True)

    if args.live:
        judge(Recognizer(connect(args).controller, android_layer=True), "live")
        return 0
    replay = _replay_module()  # saved frames: one recognizer for all of them, under the replay's limits
    with replay.Replay() as session:
        for _ in session.run(args.frame, judge):
            pass
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--adb", default=os.environ.get("MAANIKKI_ADB", DEFAULT_ADB))
    parser.add_argument("--serial", default=os.environ.get("MAANIKKI_ADB_SERIAL", DEFAULT_SERIAL))
    parser.add_argument("--input", choices=sorted(INPUT_METHODS), default="maatouch")
    parser.add_argument("--screencap", choices=sorted(SCREENCAP_METHODS), default="netcat")
    parser.add_argument("--log", default=str(DEFAULT_LOG))
    parser.add_argument("--raw", action="store_true", help="device pixels instead of the 1280x720 frame")
    parser.add_argument("--clear-touch-marker", action="store_true",
                        help=f"remove {TOUCH_MARKER.name} (an unconfirmed lift) once a reading shows nothing held")
    sub = parser.add_subparsers(dest="command", required=True)

    def with_purpose(p):
        p.add_argument("--purpose", required=True, help="why this input is sent; written to the input log")
        p.add_argument("--after", help="save a frame to this directory after the input")
        p.add_argument("--after-ms", type=int, default=600)
        return p

    sub.add_parser("info").set_defaults(func=cmd_info)
    p = sub.add_parser("capture")
    p.add_argument("--out", required=True)
    p.add_argument("--count", type=int, default=1)
    p.add_argument("--interval", type=int, default=0)
    p.add_argument("--prefix", default="")
    p.set_defaults(func=cmd_capture)
    p = with_purpose(sub.add_parser("tap"))
    p.add_argument("x", type=int)
    p.add_argument("y", type=int)
    p.add_argument("--contact", type=int, default=0)
    p.add_argument("--hold", type=int, default=0, help="hold milliseconds (down/up instead of click)")
    p.set_defaults(func=cmd_tap)
    p = with_purpose(sub.add_parser("swipe"))
    for name in ("x1", "y1", "x2", "y2"):
        p.add_argument(name, type=int)
    p.add_argument("--duration", type=int, default=300)
    p.set_defaults(func=cmd_swipe)
    p = with_purpose(sub.add_parser("key"))
    p.add_argument("keycode", type=int, help="Android KEYCODE_* number")
    p.set_defaults(func=cmd_key)
    p = with_purpose(sub.add_parser("text"))
    p.add_argument("value")
    p.set_defaults(func=cmd_text)

    def guarded(p):
        p.add_argument("--purpose", required=True, help="why this input is sent; written to the input log")
        p.add_argument("--out", required=True, help="directory for the deciding, confirming and after frames and "
                                                    f"{ATTEMPTS_FILE}")
        p.add_argument("--after-ms", type=int, default=600, help="wait before the after frame")
        return p
    p = guarded(sub.add_parser("hudtap", help="one HUD tap under the agent's rules (two frames, guard, device lift)"))
    p.add_argument("action", choices=HUD_TAP_ACTIONS)
    p.set_defaults(func=cmd_hudtap)
    p = guarded(sub.add_parser("pagetap", help="one tap on a page under the agent's rules (two frames, guard, "
                                               "device lift)"))
    p.add_argument("--title", required=True, help="the page's title starts with this (whitespace aside)")
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--back", action="store_true", help="the page's back arrow")
    group.add_argument("--text", help="the one OCR block on the frame reading exactly this text (whitespace aside); "
                                      f"only {', '.join(SURVEY_LABELS)}, each on its own pages")
    group.add_argument("--node", help="a recognised control, each only on its own screen (--title exactly that): "
                                      + ", ".join(f"{n} on {t}" for n, t in SURVEY_NODES.items()))
    p.add_argument("--roi", type=parse_roi, help="x,y,w,h where the --text block must lie (it must still be the only "
                                                 "one on the whole frame); the bottom-left UID corner is never read")
    p.set_defaults(func=cmd_pagetap)
    p = guarded(sub.add_parser("layertap", help="one tap on a screen that is not a page, under the agent's rules "
                                                "(two frames, guard, device lift); survey only, never retried"))
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--dig-confirm", action="store_true",
                       help="the dig choice modal's 确认收获: 确认收获 and 再次挖掘 each read once on one row, 再次挖掘 "
                            f"at least {CHOICE_AGAIN_CLEAR} px from the tap, no dig or forbidden word near it")
    group.add_argument("--reward", action="store_true",
                       help="blank space on the shared 恭喜获得 reward layer (its title and hint recognised, no text "
                            "near the point)")
    group.add_argument("--realm-cancel", action="store_true",
                       help="the 试炼奖励 dialog's 取消 (what 快速挑战 opens): its title, line, 取消 and 注入活跃能量 each "
                            f"read once at their places, no other dialog wording, 注入活跃能量 and any badge at least "
                            f"{REALM_CONFIRM_CLEAR} px from the tap, no realm or forbidden word near it")
    group.add_argument("--realm-overflow", action="store_true",
                       help="the 祝福闪光数量溢出 dialog's 取消 (android.realm.overflow_dialog: its title, capacity line, "
                            "question, 取消 and 确认 each read once at their places, 确认 at least "
                            f"{REALM_CONFIRM_CLEAR} px from the tap, no other dialog wording or danger word but its own); "
                            "never 确认")
    group.add_argument("--signin", action="store_true",
                       help="the daily sign-in screen's prompt 点击领取今日奖励 (android.signin.target: read exactly once "
                            "at its place, no other CJK text, no stop screen, dialog, layer, close mark or forbidden "
                            "word on the frame), no forbidden word near it")
    group.add_argument("--crown-x", action="store_true",
                       help="the x-shaped star at the 赛事嘉奖 list panel's top-right corner (the list's title in place, "
                            "the star's bright pixels in their box, no text near it)")
    group.add_argument("--photo-back", action="store_true",
                       help="the back arrow of the camera's page after the shutter (untitled; the arrow in place and "
                            "lit, 趣拼海报/编辑照片/投稿/留影 each read once in place, no dialog, no forbidden word)")
    group.add_argument("--jihua-prompt", action="store_true",
                       help="the 素材激化 realm's interaction prompt: exactly one text row in the prompt column "
                            "(move.PROMPT_COLUMN) reading exactly 打开素材激化台, no other row there, no forbidden word near")
    group.add_argument("--jihua-text", help="a label on the 素材激化 station (its title 素材激化 read at its place, the "
                                             "label read exactly once, no dialog button, no danger word near): "
                                             "survey labels only")
    group.add_argument("--jihua-material", help="a material cell on the 素材激化 station's grid, found by upstream's "
                                                 "icon (catalog game_img) at score >= 0.9, the station title in place")
    group.add_argument("--jihua-final", help="NAME:OWNED: the 素材激化 station's 「激化材料」 (the final confirmation), only "
                                              "where jihua.final_ready holds for NAME's cell and the owned count "
                                              "read before (the filled slot of 2026-12-11)")
    group.add_argument("--jihua-back", action="store_true",
                       help="the 素材激化 station's back arrow left of its title (no 选择材料 box open)")
    group.add_argument("--jihua-close", action="store_true",
                       help="the 选择材料 box's close mark at its top right (title, 清空 and 确认 read once at their places)")
    group.add_argument("--detail-close", action="store_true",
                       help="the weekly gift's 商品详情 popup's close mark (its title read once inside the popup's "
                            "panel, the close mark at its place, no stop screen, quit dialog, layer or 确认 tapped), "
                            "no forbidden word near it")
    p.add_argument("--point", type=parse_point, help="X,Y for --reward: one of the tasks' dismissal points, 600,705 "
                                                     "(redeem, the default), 800,705 (daily), 480,660 (monthly)")
    p.set_defaults(func=cmd_layertap)
    p = sub.add_parser("shell")
    p.add_argument("name", choices=sorted(DIAGNOSTICS))
    p.add_argument("--grep", help="keep only lines matching this regular expression")
    p.add_argument("--timeout", type=int, default=10000)
    p.set_defaults(func=cmd_shell)
    for name in ("steps", "gesture"):
        p = sub.add_parser(name)
        p.add_argument("file")
        p.add_argument("--purpose", required=True)
        p.add_argument("--out", help="directory for capture steps")
        p.add_argument("--report", help="write the step report as JSON")
        p.set_defaults(func=cmd_steps)
    p = sub.add_parser("bgcheck")
    p.add_argument("--purpose", required=True)
    p.add_argument("--out", required=True, help="JSON lines file to append samples to")
    p.add_argument("--samples", type=int, default=1)
    p.add_argument("--interval", type=float, default=120)
    p.set_defaults(func=cmd_bgcheck)
    p = sub.add_parser("reco")
    p.add_argument("nodes", nargs="+")
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--frame")
    group.add_argument("--live", action="store_true")
    p.add_argument("--any-roi", action="store_true")
    p.set_defaults(func=cmd_reco)
    p = sub.add_parser("screen", help="what the Android action table would tap on a frame (no input)")
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--frame", nargs="+")
    group.add_argument("--live", action="store_true")
    p.set_defaults(func=cmd_screen)
    p = sub.add_parser("fix", help="the movement backend's minimap fix and screen class on frames (no input)")
    p.add_argument("--map", required=True, help="map id in resource/navigation/maps.json, e.g. miraland")
    p.add_argument("--hint", type=float, nargs=2, required=True, metavar=("X", "Y"))
    p.add_argument("--search", type=float, default=40.0, help="search radius around the hint, map units")
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--frame", nargs="+")
    group.add_argument("--live", action="store_true", help="one capture from the emulator (no input)")
    p.set_defaults(func=cmd_fix)
    p = sub.add_parser("reco-all")
    p.add_argument("--frame", required=True)
    p.add_argument("--filter")
    p.add_argument("--any-roi", action="store_true")
    p.add_argument("--json")
    p.set_defaults(func=cmd_reco_all)
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        # SIGTERM (`timeout` sends it) becomes an interrupt: every command's release and recovery path runs for it.
        with terminate_as_interrupt():
            if hasattr(args, "purpose"):  # every command that sends input
                _plain_argument("--purpose", args.purpose)
                check_touch_marker(args)
            return args.func(args)
    except ProbeError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
