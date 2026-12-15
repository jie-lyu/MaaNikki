"""One photo a game day for 朝夕心愿 / 星海拾光 on the Android client (拍照; page track lead 51, 2026-12-10), behind each
task's off-by-default switch (options.DAILY_PHOTO). The maintainer approved the shutter on 2026-12-09 (「都可以」): a
photo is saved to the album; it is never deleted here (upstream's ZhaoxiPhoto/XinghaiPhoto delete the new photo; on
Android nothing is deleted, the album is never opened).

HUD -> the camera icon right of the minimap (the named action 「拍照」, actions.camera_exposed) -> the camera page
「大喵相机」 ready (read_screen: a page titled exactly so or 「大喵相机·普通模式」 (TITLES), with its back arrow; the shutter lit, nothing over it) -> one
shutter tap, decided and confirmed on two fresh frames showing that whole state (pages.tap_on_page, no retry), never
next to a forbidden word -> what follows.

What the device showed (survey 2026-12-10 02:58, 1280x720): the title 「大喵相机」 at ~[90,20,115,33] beside the back
arrow; the shutter a cream-white disk at (1193,363) on the right (radius ~38-40: it grows a little while the dotted
ring around it changes; the disk's inside, radius <= 32, reads BGR ~213/220/223 to 215/227/233 on both looks), the
zoom 「3.2×」 left of it; a column of icons on the left (filters, poses, light, settings), a strip of thumbnails at the
bottom, five icons at the top right; no text near the shutter, no Android dialog. The back arrow led back to the HUD.

After the shutter (first real shutter, 2026-12-10 03:09): a page showing the photo full-screen (PREVIEW_LABELS; its
title not read, so read_screen leaves it unknown), left by its back arrow to the camera page, then by the camera's back
arrow to the HUD (both done on the device by the probe's guarded taps at 03:11-03:12). Upstream's PC flow confirms the
photo taken and leaves by Esc; it saves, uploads and edits nothing (the shutter alone takes the photo), and neither
does this. Any other screen after the shutter has its frames saved, the run ended (realm.end_run: no later task starts
from an unseen screen) and nothing more sent.

The photo is recorded per game account before the tap (RECORD_NAME, claim_records.PendingRecord): an entry of the
current game day ``{"sent_at", "presses"}`` means today's shutter went out, and no press follows (risk 722). Only a
preview wait during which every frame was the camera page itself and which ran out there adds ``"preview":
"not_seen"``; such an entry (exactly those three keys, an aware press time of today's game day, one press) lets the
task press again while the wish page reads the photo wish with progress left (wish_scan.open_wishes, known), at most
MAX_PRESSES a day. A marker that cannot be written, an entry of the old form or a broken one never allows a retake.
No shutter within realm.SPEND_MARGIN before the game day's reset (checked again on both tap frames). An entry of an earlier game day is cleared before
today's photo. A record that cannot be written refuses the tap (RecordError); a press proven unsent puts the entry
back as it was. Both tap frames also need the account told at the start and the entry's game day still current.

The frames around a press (Shot: the two tap frames before it, every frame waited on after it) stay in memory and are
saved, masked like any stop frame, only when the step stops after the shutter; a preview wait that ends on
STILL_FRAMES identical frames says 「画面没有变化」 (risk 721), not the timeout.
"""
from __future__ import annotations

import numpy as np

from android import actions, claim_records, pages, reward_layer

TITLE = "大喵相机"
# The camera page's whole titles (risk 708): 「大喵相机」 (survey 2026-12-10) and 「大喵相机·普通模式」 (both stops of
# 2026-12-11 12:48 and 12:53, the dot U+00B7 as OCR gave it; whitespace around it aside, pages.title_is). Any other
# suffix (another mode) is not the ready camera page.
TITLES = (TITLE, f"{TITLE}·普通模式")
SHUTTER = "MaaNikki_Android_PhotoShutter"  # ColorMatch on the disk's inscribed square; its box is the tap target
SHUTTER_CENTRE = (1193, 363)
SHUTTER_INNER = 32  # radius of the disk's inside on both looks (the disk itself reaches 38-40)
SHUTTER_GREY_P5 = 185  # 5th percentile of the inside's grey: device frames 2026-12-10 >= 200 (BGR ~213/220/223)
SHUTTER_GREY_STD = 14  # its spread (a flat disk; text, a dimming popup edge or a hand over it spread it)
SHUTTER_CLEAR = (1143, 313, 100, 100)  # no text may be read over the shutter and its rim (OCR)
OPEN_WAIT = 6  # seconds from the camera icon's tap to the ready camera page
AFTER_WAIT = 6  # seconds from the shutter to the page after it (preview_back)
LEAVE_WAIT = 5  # seconds from the preview's back arrow to the camera page
PREVIEW = "拍完照片的预览页"
# Shutter presses a game day by this task: a loop guard of ours, not the maintainer's limit (12-12: photos are free to
# take), so that a preview never seen cannot press on every run (risk 722).
MAX_PRESSES = 2
# Trailing frames of the preview wait identical outside the UID places (still_run) that make its stop 「画面没有
# 变化」 (risk 721; 12-12: every capture from the stop frame on identical, one frame per ~1.2 s).
STILL_FRAMES = 3
RECORD_NAME = "photo_record.json"
# Risk 735: the shutter froze the game on BlueStacks 3 times out of 7 (its RenderThread blocked for good during the
# game's own photo readback). Every screencap is a new process opening a fresh connection to BlueStacks' GPU channel;
# the leading reading is that one landing inside that readback (just after the shutter's lift, before the white flash)
# deadlocks it. Both bounds below are on the host's time.monotonic (AndroidRuntime._capture's ``dispatched`` sample,
# DeviceInputState), never on device time.
# No frame request of any kind (QuietDispatch in android.device: _capture's screencap post, a fast frame's GET) for
# this long, opened at the band's end, with admission closed (no timed limit, QuietDispatch.close_pending) through
# the Click, reopened right after it returns (its lift confirmed) and from the tap call's return (after the tap's 1 s
# pause). Messages wait only for the timed window (session's message_override hold), never for the closed admission:
# on the device 12-15 evening, 10 messages posted within 10 ms (19:05:31.24) came with only 2 screencap connections,
# both at the task's own ~0.7 s capture cadence (a message's run_task takes no screencap).
# Evidence for the length: one fine run, filmed, flashed ~1.16 s and
# showed the preview ~1.9 s after the lift; the frozen runs were the slow ones (camera icon -> shutter >= 5.02 s, the
# fine ones <= 4.99 s); the 12-10 03:09 run took no capture for 35 s after the shutter and was fine.
QUIET_AFTER_SHUTTER_S = 8
# The band before the press (pages.tap_on_page's band): the shutter goes no sooner than this after the latest
# capture's dispatch, still within actions.CONFIRM_DEADLINE_S of the confirming frame's: each screencap's GPU
# connection is gone within 0.7 s (the same connection id was reused by captures 0.7 s apart).
PRESS_GAP_S = 0.8
KEY = "photo"
RECORD_BROKEN = ("拍照的安卓记录（数据目录里的 config/android/accounts/<账号>/photo_record.json）读不出或写不进，"
                 "为免多拍，没有按快门")

_YY, _XX = np.mgrid[-SHUTTER_INNER:SHUTTER_INNER + 1, -SHUTTER_INNER:SHUTTER_INNER + 1]
_INSIDE = np.hypot(_XX, _YY) <= SHUTTER_INNER


# The page after the shutter (device 2026-12-10 03:09, first real shutter): the photo full-screen with a dashed frame,
# the back arrow at the top left (its title not read), a share button 「0/10」 on the right, a rotate button 「90」
# bottom left, and at the bottom right 「趣拼海报」 and 「编辑照片」 (editors) and 「投稿」 (16/100) and 「留影」 (20/100,
# a cloud icon: uploads). None of them is ever tapped; the page is left by its back arrow only.
PREVIEW_LABELS = {"趣拼海报": (809, 651, 87, 26), "编辑照片": (923, 651, 86, 26), "投稿": (1058, 626, 46, 28),
                  "留影": (1179, 626, 46, 29)}
PREVIEW_READ = (780, 600, 500, 90)  # where the four labels are read (OCR)
PREVIEW_TOLERANCE = 12  # px a label's box may lie off its place
ARROW_PLACE = (37, 22, 40, 40)  # the back arrow's box on the camera page and the preview (the camera's back: (56,41))


class Stop(Exception):
    """Something unexpected, or the designed stop after the shutter: report it and send nothing more. ``frames`` are
    saved."""

    def __init__(self, reason, frames=()):
        super().__init__(reason)
        self.frames = [frame for frame in frames if frame is not None]


class PhotoRecord(claim_records.PendingRecord):
    def __init__(self, root, binding):
        super().__init__(root, binding, RECORD_NAME, {KEY}, RECORD_BROKEN)

    def put(self, entry):
        """Today's entry set to ``entry`` (None: removed)."""
        self._change(lambda pending: (pending.pop(KEY, None) if entry is None else pending.__setitem__(KEY, entry))
                     or True)

    def not_seen(self, written):
        """The preview wait ended without the preview: the entry ``written`` before this press (and only it) marked."""
        self._change(lambda pending: pending.get(KEY) == written and pending[KEY].update(preview=NOT_SEEN) is None)


NOT_SEEN = "not_seen"


def presses(entry) -> int:
    """The presses an entry records (1 for an entry written before they were counted; MAX_PRESSES when unreadable)."""
    value = entry.get("presses", 1)
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 1 else MAX_PRESSES


def retake(entry, wish_open, now=None) -> bool:
    """Risk 722: whether today's ``entry`` lets the task press again: exactly the keys sent_at, presses and preview,
    its preview observed not seen, an aware press time of the game day of ``now``, an int count below MAX_PRESSES,
    and the photo wish read with progress left (``wish_open``). Anything else: no."""
    from datetime import datetime
    from account_state import game_day
    try:
        sent = datetime.fromisoformat(str(entry.get("sent_at")))
    except ValueError:
        return False
    count = entry.get("presses")
    return bool(wish_open) and set(entry) == {"sent_at", "presses", "preview"} and entry["preview"] == NOT_SEEN \
        and sent.tzinfo is not None and game_day(sent) == game_day(now) and type(count) is int \
        and 1 <= count < MAX_PRESSES


def still_run(frames) -> int:
    """How many of ``frames`` (oldest first), counted back from the last, are pixel-identical to the last outside the
    UID places that saved frames mask (the 美鸭梨 menu's panel, session.masked_frame, and the HUD's bottom-left corner,
    diagnostics.diagnostic_image, which holds the ping too): 0 without a frame. A live game scene changes between
    captures; a run of identical ones is a picture that stopped (risk 721)."""
    from android.session import masked_frame
    from diagnostics import diagnostic_image
    if not frames or getattr(frames[-1], "ndim", 0) != 3:
        return 0  # a missing last frame breaks the run, and so does one before it
    last, run = diagnostic_image(masked_frame(frames[-1]))[0], 1
    for frame in reversed(frames[:-1]):
        if getattr(frame, "ndim", 0) != 3 or frame.shape != frames[-1].shape \
                or not np.array_equal(diagnostic_image(masked_frame(frame))[0], last):
            break
        run += 1
    return run


def skip_reason(entry) -> str:
    if entry.get("preview") != NOT_SEEN:
        return "已经按过快门"
    if presses(entry) >= MAX_PRESSES:
        return f"已经按了 {MAX_PRESSES} 次快门"
    return "按过快门没看到照片预览，但心愿页上没有读到还有进度的拍照心愿"


class Shot:
    """One shutter press: the frames around it, kept in memory (``before``: the last two tap frames accepted;
    ``after``: every frame the preview wait judged), and what each tap frame must still hold (``rt``, ``binding``:
    the account told at the start; ``written``: the entry written before the press, whose game day must be today)."""

    def __init__(self, record=None, rt=None, binding=None, written=None):
        self.before, self.after, self.camera_only = [], [], True
        self.sent, self.inputs = False, (None, None)  # press: whether the tap went out; the input counts around it
        self.record, self.rt, self.binding, self.written = record, rt, binding, written

    def accept(self, frame, recognize) -> bool:
        ok = accept(frame, recognize) and (self.binding is None or self.binding.valid(self.rt)) and self.still_valid()
        if ok:
            self.before = [*self.before[-1:], frame]
        return ok

    def still_valid(self) -> bool:
        """accept's clock and record conditions alone (no frame, no OCR, no capture): the written entry still of
        today's game day and no game-day reset within realm's margin. Risk 735: asked again right before the shutter
        when the band (PRESS_GAP_S) slept after the confirming frame's checks (pages.tap_on_page's ``band``)."""
        from android import realm
        from android.daily import sent_on_earlier_day
        return (self.written is None or not sent_on_earlier_day(self.written)) and not realm.near_reset(realm.now())

    def not_seen(self):
        """Mark the entry retakable; a marker that cannot be written leaves it not retakable (the safe side)."""
        if self.record is not None:
            try:
                self.record.not_seen(self.written)
            except claim_records.RecordError:
                pass


def shutter_lit(frame) -> bool:
    """The shutter's flat cream-white inside at its place on this BGR frame: its grey bright and even."""
    if frame is None or getattr(frame, "shape", (0, 0))[:2] != (720, 1280):
        return False
    x, y = SHUTTER_CENTRE
    patch = frame[y - SHUTTER_INNER:y + SHUTTER_INNER + 1, x - SHUTTER_INNER:x + SHUTTER_INNER + 1]
    grey = patch.astype(np.float32).mean(axis=2)[_INSIDE]
    return float(np.percentile(grey, 5)) >= SHUTTER_GREY_P5 and float(grey.std()) <= SHUTTER_GREY_STD


def text_over_shutter(recognize):
    """None when OCR over SHUTTER_CLEAR reads nothing text-like (one glyph of a non-CJK character is the disk's own
    art at most), else what refuses: "check" (OCR could not run) or "text"."""
    result = recognize(actions.EXPOSED_TEXT, {"roi": list(SHUTTER_CLEAR)})
    if result is None:
        return "check"
    for text, _box in actions._blocks(result):
        if len(text) >= 2 or actions._cjk(text):
            return "text"
    return None


def ready(screen, frame, recognize) -> bool:
    """The camera page ready for the shutter on this frame: read_screen's page titled exactly one of TITLES (its back arrow
    lit; the 重复登录提醒, quit dialog and modal checks ran and found nothing), the shutter lit and matched in place,
    nothing text-like over it, and no forbidden word anywhere on the frame (the shared full-frame OCR)."""
    if not pages.is_exactly(screen, TITLES) or not shutter_lit(frame):
        return False
    found = recognize(SHUTTER)
    if found is None or not actions._hit(found) or not actions._near(actions._box(found), [*SHUTTER_CENTRE, 1, 1]):
        return False
    forbidden = recognize(pages.FORBIDDEN)
    if forbidden is None or actions._hit(forbidden):
        return False
    return text_over_shutter(recognize) is None


def preview_labels(recognize):
    """True when the four labels of the page after the shutter are each read exactly once within PREVIEW_TOLERANCE
    of their place (other blocks there, e.g. the counts 「16/100」, may be read too), False when not, None when the OCR
    could not run."""
    result = recognize(actions.EXPOSED_TEXT, {"roi": list(PREVIEW_READ)})
    if result is None:
        return None
    blocks = actions._blocks(result)
    for label, place in PREVIEW_LABELS.items():
        found = [box for text, box in blocks if text == label]
        if len(found) != 1 or any(abs(a - b) > PREVIEW_TOLERANCE for a, b in zip(found[0], place)):
            return False
    return True


def preview_back(screen, recognize):
    """``(target, refusal)`` for the back arrow of the page after the shutter on one frame: read_screen does not take
    the frame for the HUD, a page, a modal, the quit dialog or the 重复登录提醒 (the page's title is not read: an
    "unknown" frame); the back arrow matched at ARROW_PLACE and lit; the four labels in place (preview_labels); no
    shared forbidden word on the frame."""
    if screen is None or screen.kind != "unknown":
        return None, f"the frame is recognised as {getattr(screen, 'kind', None)}"
    seen = actions.duplicate_login(recognize)
    if seen is not False:
        return None, "the duplicate-login stop screen is read (or its check could not run)"
    for node in (actions.QUIT_TITLE, actions.QUIT_CANCEL, actions.MODAL_CLOSE):
        result = recognize(node)
        if result is None or actions._hit(result):
            return None, "a dialog's part is read (or its check could not run)"
    arrow = recognize(actions.BACK_ARROW)
    if arrow is None or not actions._hit(arrow) \
            or any(abs(a - b) > PREVIEW_TOLERANCE for a, b in zip(actions._box(arrow), ARROW_PLACE)):
        return None, "the back arrow is not at its place"
    lit = recognize(actions.BACK_ARROW_LIT, {"roi": actions._box(arrow)})
    if lit is None or not actions._hit(lit):
        return None, "the back arrow is not lit"
    labels = preview_labels(recognize)
    if not labels:
        return None, "the preview's four labels are not read in place" if labels is False else "the label OCR failed"
    forbidden = recognize(pages.FORBIDDEN)
    if forbidden is None or actions._hit(forbidden):
        return None, "a forbidden word is read on the frame (or its check could not run)"
    return actions._box(arrow), None


def accept(frame, recognize) -> bool:
    """pages.tap_on_page's accept for the shutter: ready on that frame (its screen read again from ``recognize``)."""
    return ready(actions.read_screen(recognize), frame, recognize)


def today_entry(record, rt):
    """Today's entry (a press of this game day, its tap may have gone out), or None. One of an earlier game day is
    cleared first (the account told at the start still valid)."""
    from android.daily import sent_on_earlier_day
    entries = record.load()["pending"]
    if KEY not in entries:
        return None
    if not sent_on_earlier_day(entries[KEY]):
        return entries[KEY]
    if not record.binding.valid(rt):
        raise Stop("开始时认出游戏账号之后焦点变过，没法确认还是同一个账号，没有拍照，记录也没有改")
    record.clear(KEY)
    return None


def open_camera(rt):
    """HUD -> the camera page ready: ``(screen, frame, recognize)`` or None when the run stopped. The HUD and a camera
    page not ready yet (its opening, the shutter's animation) are waited through up to OPEN_WAIT, a page or the HUD
    fading only briefly; anything else raises pages.FrameMismatch with that frame."""
    if not rt.key("camera"):
        return None
    return pages.wait_screen(
        rt, "打开相机", ready,
        lambda screen, _frame, _recognize: (screen is not None and screen.kind == "hud")
        or pages.is_exactly(screen, TITLES),
        OPEN_WAIT, fade=pages.FADE_ALLOWANCE)


def take(rt, root, binding, sent_inputs, wish_open=False) -> bool | None:
    """Today's photo for the account ``binding`` (told on the HUD, which the run is on), back on the HUD after it:
    True when taken and back (or nothing to press today: nothing sent), None when the run stopped before the shutter,
    Stop or a pages error otherwise. After the shutter any failure saves its frames, ends the run (end_run) and
    raises. ``sent_inputs()``: the process's input count (claim_records.sent_inputs); ``wish_open``: the photo wish
    read open on the wish page (retake)."""
    from android import realm
    if realm.near_reset(realm.now()):
        rt.log("拍照：离游戏每天的重置不到 10 分钟，这次不按快门（记录按游戏日算）。")
        return True
    record = PhotoRecord(root, binding)
    entry = today_entry(record, rt)
    if entry is not None and not retake(entry, wish_open, realm.now()):
        rt.log(f"拍照：这个游戏账号今天（游戏日）{skip_reason(entry)}，这次不再拍。")
        return True
    count = 1 if entry is None else presses(entry) + 1
    if count > 1:
        rt.log(f"拍照：今天按过快门但没看到照片预览，心愿页上拍照的心愿还有进度：再拍一次（今天第 {count} 次，最多 {MAX_PRESSES} 次）。")
    try:
        if open_camera(rt) is None or rt.stopped:
            return None
    except STEP_ERRORS as error:  # risk 709: before the shutter, nothing recorded: the task may walk back
        if entry is not None:
            raise  # a retake: the day's earlier press stays on record, so the stop stays final
        raise claim_records.StepNotDone(error) from error
    if not binding.valid(rt):
        raise Stop("开始时认出游戏账号之后焦点变过，没法确认还是同一个账号，没有按快门")
    written = {"sent_at": claim_records.now_text(), "presses": count}
    shot = Shot(record, rt, binding, written)
    record.put(written)  # RecordError: no tap
    try:
        if not press(rt, shot, sent_inputs, lambda: record.put(entry)):
            return None
    except STEP_ERRORS as error:  # risk 709: a refused shutter, proven unsent and its record taken back
        if not shot.sent and claim_records.not_recorded(*shot.inputs, record, KEY):
            raise claim_records.StepNotDone(error) from error
        raise
    return after_press(rt, shot)


def press(rt, shot, sent_inputs, take_back=None) -> bool | None:
    """The guarded shutter tap, shared by take and the dev entry (android.photo_shot): pages.tap_on_page on the ready
    camera page (shot.accept on both tap frames, no retry, the whole title) with risk 735's band (PRESS_GAP_S) and
    quiet window (QUIET_AFTER_SHUTTER_S), admission closed through the Click and the window opened when it returns
    (tap_on_page); here admission is reopened in any case and the window lengthened from the tap call's return when
    the tap may have gone out (sent, or the input count moved or could not be read). Whenever the tap is not known sent, any open window is waited out here (hold_quiet) before anything else:
    then a tap that may have gone out ends the run (end_run), one proven unsent calls ``take_back`` (the record put
    back). True: sent; None: the run stopped first. ``shot.sent`` and ``shot.inputs`` (the input counts before and
    after) tell the caller's refusal handling. Raises as tap_on_page does."""
    from android.device import device_input
    before, shot.sent, now = sent_inputs(), False, None
    try:
        if not pages.tap_on_page(rt, TITLES, SHUTTER, accept=shot.accept, retry=False, exact=True, delay=1.0,
                                 band=(PRESS_GAP_S, shot.still_valid), quiet=QUIET_AFTER_SHUTTER_S):
            return None
        shot.sent = True
    finally:
        now = sent_inputs()
        shot.inputs = (before, now)
        uncertain = now is None or before is None or now != before
        # risk 735: admission reopened in any case (a Click refused unsent too), the window from the tap call's return
        device_input().open_after_click(QUIET_AFTER_SHUTTER_S if shot.sent or uncertain else 0)
        if not shot.sent:
            hold_quiet()  # risk 735: also a window a Click refused unsent left open, before any log or stop
        if not shot.sent and uncertain:
            end_run(rt)  # the shutter may have gone out: no later task starts from what follows it
        elif not shot.sent and take_back is not None:
            claim_records.take_back_if_unsent(before, now, take_back)
    return True


def hold_quiet() -> None:
    """Risk 735: an open quiet window waited out (nothing captured, sent, logged or posted) after a press, so that no
    capture after it (a message node, the next pipeline node or task, the client's screenshot view once the run ended)
    lands inside it. Only a genuine parent death ends it early; the client's Stop waits it out
    (DeviceInputState.hold_quiet): the client waits up to 10 s for the tasker to stop before it goes on."""
    from android.device import device_input
    device_input().hold_quiet()


def after_press(rt, shot) -> bool | None:
    """After the shutter went out: after_shutter, every failure saving ``shot``'s frames (and its own) and ending the
    run (stop_after_shutter); a False while the run still runs (a capture that failed) is such a failure too."""
    try:
        back = after_shutter(rt, shot)
    except (Stop, pages.PageMismatch) as error:
        frames = getattr(error, "frames", None) or [getattr(error, "frame", None)]
        stop_after_shutter(rt, str(error), frames, shot)
        raise Stop(f"按了一次快门（照片已存进相册，不会删除）之后：{error}") from None
    except BaseException as error:
        stop_after_shutter(rt, f"出错（{type(error).__name__}）", [], shot)
        raise
    hold_quiet()  # risk 735: a wait ended by a stop inside the window is waited out before anything is logged
    if back:
        rt.log("拍照：按了一次快门，照片存进了相册（不删除），已回到大世界。")
        return True
    if not rt.stopped:
        reason = "截不到画面，没能确认照片和回去的路"
        stop_after_shutter(rt, reason, [], shot)
        raise Stop(f"按了一次快门（照片已存进相册，不会删除）之后{reason}")
    return None


def preview_seen(screen, _frame, recognize) -> bool:
    return preview_back(screen, recognize)[0] is not None


def preview_pending(screen, recognize) -> bool:
    """Risk 711: a frame after the shutter that is not the preview yet (preview_back refused) and shows nothing
    dangerous: untitled (read_screen took it for no HUD, page, modal, quit dialog or 重复登录提醒), and no
    duplicate-login header, no dialog part, no reward layer (reward_layer.layer_evidence) and no forbidden word read on it,
    each check that could not run counting as seen. Such a frame is waited through within AFTER_WAIT."""
    if screen is None or screen.kind != "unknown" or actions.duplicate_login(recognize) is not False:
        return False
    for node in (actions.QUIT_TITLE, actions.QUIT_CANCEL, actions.MODAL_CLOSE):
        result = recognize(node)
        if result is None or actions._hit(result):
            return False
    if reward_layer.layer_evidence(recognize):
        return False
    forbidden = recognize(pages.FORBIDDEN)
    return forbidden is not None and not actions._hit(forbidden)


def log_preview(rt, start, screen, refusal, pending) -> None:
    """One detail line (the task's message file, not shown) per frame judged while waiting for the preview (risk
    711): its time since the shutter, its kind, preview_back's verdict (the condition that refused) and whether it is
    waited through. Never decides anything."""
    import json
    import time
    try:
        line = {"t": round(time.monotonic() - start, 2), "screen": getattr(screen, "kind", None),
                "verdict": refusal or "preview", "waited": pending}
        rt.log("photo preview read " + json.dumps(line, ensure_ascii=False, default=str), detail=True)
    except (OSError, ValueError, TypeError, AttributeError):
        pass


def after_shutter(rt, shot=None) -> bool:
    """The shutter went out: the page after it (preview_back) within AFTER_WAIT (the camera page, frames with
    nothing recognised and, risk 711, frames not the preview yet with nothing dangerous on them, preview_pending, are
    waited through; each frame's verdict is a detail line, log_preview), its back arrow (pages.tap_on_layer: preview_back on both tap frames, the
    tap at the arrow found on the confirming frame), the camera page again within LEAVE_WAIT, its back arrow
    (pages.tap_on_page, no retry), and the HUD (pages.left_page). False when the run stopped; Stop or a pages error
    with the frame on anything else. Upstream's PC flow does the same: it confirms the photo taken and leaves by Esc;
    no save, upload or edit step (the shutter alone takes the photo). ``shot`` (Shot) keeps each waited frame; a wait
    that ends with no preview on a frame it waits through marks the entry not seen (shot.not_seen; risk 722), and one
    ending on STILL_FRAMES identical frames stops with 「画面没有变化」 and the wait's own reason (risk 721). Risk 735:
    the shutter's quiet window is waited out first (no capture; False on a stop), so AFTER_WAIT counts from its end."""
    import time
    from android.device import device_input
    start, shot = time.monotonic(), shot or Shot()
    if not device_input().wait_quiet(lambda: rt.stopped):
        return False

    def seen(screen, frame, recognize):
        shot.after.append(frame)
        shot.camera_only = shot.camera_only and pages.is_exactly(screen, TITLES)
        box, refusal = preview_back(screen, recognize)
        if box is not None:
            log_preview(rt, start, screen, None, False)
        else:  # risk 711: every frame's verdict on record; the camera page or a harmless frame waited through
            log_preview(rt, start, screen, refusal,
                        pages.is_exactly(screen, TITLES) or preview_pending(screen, recognize))
        return box is not None

    def waiting(screen, _frame, recognize):
        return pages.is_exactly(screen, TITLES) or preview_pending(screen, recognize)
    try:
        if pages.wait_screen(rt, "按快门之后等照片预览", seen, waiting, AFTER_WAIT) is None:
            return False
    except pages.FrameMismatch as error:
        if shot.camera_only and shot.after and error.frame is shot.after[-1]:
            shot.not_seen()  # every frame after the press the camera page, and the wait ran out on the last of them
        still = still_run(shot.after)
        if still >= STILL_FRAMES:
            raise Stop(f"按快门之后等照片预览时画面没有变化（最后 {still} 张截图除 UID 角落外一模一样，游戏画面可能卡住了；"
                       f"{error}）", [error.frame]) from None
        raise

    def arrow(screen, recognize):
        box, _refusal = preview_back(screen, recognize)
        return touch_point(box) if box is not None else None
    if not pages.tap_on_layer(rt, PREVIEW, lambda screen, recognize: arrow(screen, recognize) is not None,
                              touch_point(ARROW_PLACE), locate=arrow):
        return False
    if pages.wait_screen(rt, "从照片预览回到相机", lambda screen, _frame, _recognize: pages.is_exactly(screen, TITLES),
                         preview_seen, LEAVE_WAIT, fade=pages.FADE_ALLOWANCE) is None:
        return False
    if not pages.tap_on_page(rt, TITLES, actions.BACK_ARROW, retry=False, exact=True):
        return False
    outcome, frame, screen = pages.left_page(rt, TITLES)
    if outcome is None:
        return False
    if outcome != "left" or screen is None or screen.kind != "hud":
        raise Stop("点了「大喵相机」的返回箭头之后没有回到大世界", [frame])
    return True


def stop_after_shutter(rt, reason, frames, shot=None) -> None:
    """After the shutter, something unseen: its frames and the press's (``shot``: the tap frames, then every waited
    frame; each frame once) saved and the reason logged while the run still runs, then the run ends (end_run), so no
    later task starts from that screen. Risk 735: an open quiet window is waited out first (hold_quiet), before
    anything is saved, logged (rt.log may post a pipeline node) or stopped (end_run)."""
    hold_quiet()
    try:
        before = list(shot.before) if shot is not None else []
        after = (list(shot.after) if shot is not None else []) + list(frames)
        for stage, kept in (("before", before), ("after", after)):
            unique = [frame for i, frame in enumerate(kept) if frame is not None
                      and not any(frame is other for other in kept[:i])]
            for index, frame in enumerate(unique):
                rt.diagnostic(f"android_photo_{stage}_shutter_{index}", reason, image=frame)
        rt.log(f"拍照：按了一次快门（照片已存进相册，不会删除）之后{reason}，没有再点；这一轮后面的任务不再开始，请在游戏里看一下。")
    finally:
        end_run(rt)


# The stops of the way to the shutter (risk 709): this module's own and any page error (pages.PageMismatch and its
# kin are actions.ScreenUnrecognised). Before the shutter they become claim_records.StepNotDone; the account check
# and a record that cannot be written stay final.
STEP_ERRORS = (Stop, actions.ScreenUnrecognised)


def touch_point(box):
    from android import touch_point as point
    return point(list(box))


def end_run(rt) -> None:
    """realm.end_run (here, so that the tests can see it)."""
    from android.realm import end_run as end
    end(rt)
