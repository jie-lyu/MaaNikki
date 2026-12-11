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

The photo is recorded per game account before the tap (RECORD_NAME, claim_records.PendingRecord): a record written on
the current game day means today's photo was taken (or its tap may have gone out), and no second shutter is pressed
that day; a record of an earlier game day is cleared before today's photo. A record that cannot be written refuses
the tap (RecordError); one taken back only when the input count proves nothing went down.
"""
from __future__ import annotations

import numpy as np

from android import actions, claim_records, pages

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
RECORD_NAME = "photo_record.json"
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


def today_done(record, rt) -> bool:
    """Whether today's photo is recorded (or its tap may have gone out): a record of this game day. One of an earlier
    game day is cleared first (the account told at the start still valid)."""
    from android.daily import sent_on_earlier_day
    entries = record.load()["pending"]
    if KEY not in entries:
        return False
    if not sent_on_earlier_day(entries[KEY]):
        return True
    if not record.binding.valid(rt):
        raise Stop("开始时认出游戏账号之后焦点变过，没法确认还是同一个账号，没有拍照，记录也没有改")
    record.clear(KEY)
    return False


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


def take(rt, root, binding, sent_inputs) -> bool | None:
    """Today's one photo for the account ``binding`` (told on the HUD, which the run is on), back on the HUD after it:
    True when taken and back (or already recorded today: nothing sent), None when the run stopped before the shutter,
    Stop or a pages error otherwise. After the shutter any failure saves its frames, ends the run (end_run) and
    raises. ``sent_inputs()``: the process's input count (claim_records.sent_inputs)."""
    record = PhotoRecord(root, binding)
    if today_done(record, rt):
        rt.log("拍照：这个游戏账号今天（游戏日）已经拍过一张照片（或者按过快门还没确认），这次不再拍。")
        return True
    try:
        if open_camera(rt) is None or rt.stopped:
            return None
    except STEP_ERRORS as error:  # risk 709: before the shutter, nothing recorded: the task may walk back
        raise claim_records.StepNotDone(error) from error
    if not binding.valid(rt):
        raise Stop("开始时认出游戏账号之后焦点变过，没法确认还是同一个账号，没有按快门")
    before = sent_inputs()
    record.mark(KEY)  # RecordError: no tap
    sent, now = False, None
    try:
        try:
            if not pages.tap_on_page(rt, TITLES, SHUTTER, accept=accept, retry=False, exact=True, delay=1.0):
                return None
            sent = True
        finally:
            now = sent_inputs()
            if not sent and (now is None or before is None or now != before):
                end_run(rt)  # the shutter may have gone out: no later task starts from what follows it
            elif not sent:
                claim_records.take_back_if_unsent(before, now, lambda: record.clear(KEY))
    except STEP_ERRORS as error:  # risk 709: a refused shutter, proven unsent and its record taken back
        if not sent and claim_records.not_recorded(before, now, record, KEY):
            raise claim_records.StepNotDone(error) from error
        raise
    try:
        back = after_shutter(rt)
    except (Stop, pages.PageMismatch) as error:
        frames = getattr(error, "frames", None) or [getattr(error, "frame", None)]
        stop_after_shutter(rt, str(error), frames)
        raise Stop(f"按了一次快门（照片已存进相册，不会删除）之后：{error}") from None
    except BaseException:
        end_run(rt)
        raise
    if back:
        rt.log("拍照：按了一次快门，照片存进了相册（不删除），已回到大世界。")
    return back or None


def preview_seen(screen, _frame, recognize) -> bool:
    return preview_back(screen, recognize)[0] is not None


def preview_pending(screen, recognize) -> bool:
    """Risk 711: a frame after the shutter that is not the preview yet (preview_back refused) and shows nothing
    dangerous: untitled (read_screen took it for no HUD, page, modal, quit dialog or 重复登录提醒), and no
    duplicate-login header, no dialog part, no reward layer (dig.layer_evidence) and no forbidden word read on it,
    each check that could not run counting as seen. Such a frame is waited through within AFTER_WAIT."""
    from android import dig
    if screen is None or screen.kind != "unknown" or actions.duplicate_login(recognize) is not False:
        return False
    for node in (actions.QUIT_TITLE, actions.QUIT_CANCEL, actions.MODAL_CLOSE):
        result = recognize(node)
        if result is None or actions._hit(result):
            return False
    if dig.layer_evidence(recognize):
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


def after_shutter(rt) -> bool:
    """The shutter went out: the page after it (preview_back) within AFTER_WAIT (the camera page, frames with
    nothing recognised and, risk 711, frames not the preview yet with nothing dangerous on them, preview_pending, are
    waited through; each frame's verdict is a detail line, log_preview), its back arrow (pages.tap_on_layer: preview_back on both tap frames, the
    tap at the arrow found on the confirming frame), the camera page again within LEAVE_WAIT, its back arrow
    (pages.tap_on_page, no retry), and the HUD (pages.left_page). False when the run stopped; Stop or a pages error
    with the frame on anything else. Upstream's PC flow does the same: it confirms the photo taken and leaves by Esc;
    no save, upload or edit step (the shutter alone takes the photo)."""
    import time
    start = time.monotonic()

    def seen(screen, _frame, recognize):
        box, refusal = preview_back(screen, recognize)
        if box is not None:
            log_preview(rt, start, screen, None, False)
        else:  # risk 711: every frame's verdict on record; the camera page or a harmless frame waited through
            log_preview(rt, start, screen, refusal,
                        pages.is_exactly(screen, TITLES) or preview_pending(screen, recognize))
        return box is not None

    def waiting(screen, _frame, recognize):
        return pages.is_exactly(screen, TITLES) or preview_pending(screen, recognize)
    if pages.wait_screen(rt, "按快门之后等照片预览", seen, waiting, AFTER_WAIT) is None:
        return False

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


def stop_after_shutter(rt, reason, frames) -> None:
    """After the shutter, something unseen: its frames saved and the reason logged while the run still runs, then the
    run ends (end_run), so no later task starts from that screen."""
    try:
        for index, frame in enumerate(frame for frame in frames if frame is not None):
            rt.diagnostic(f"android_photo_after_shutter_{index}", reason, image=frame)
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
