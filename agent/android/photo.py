"""One photo a game day for 朝夕心愿 / 星海拾光 on the Android client (拍照; page track lead 51, 2026-12-10), behind each
task's off-by-default switch (options.DAILY_PHOTO). The maintainer approved the shutter on 2026-12-09 (「都可以」): a
photo is saved to the album; it is never deleted here (upstream's ZhaoxiPhoto/XinghaiPhoto delete the new photo; on
Android nothing is deleted, the album is never opened).

HUD -> the camera icon right of the minimap (the named action 「拍照」, actions.camera_exposed) -> the camera page
「大喵相机」 ready (read_screen: a page titled exactly so, with its back arrow; the shutter lit, nothing over it) -> one
shutter tap, decided and confirmed on two fresh frames showing that whole state (pages.tap_on_page, no retry), never
next to a forbidden word -> what follows.

What the device showed (survey 2026-12-10 02:58, 1280x720): the title 「大喵相机」 at ~[90,20,115,33] beside the back
arrow; the shutter a cream-white disk at (1193,363) on the right (radius ~38-40: it grows a little while the dotted
ring around it changes; the disk's inside, radius <= 32, reads BGR ~213/220/223 to 215/227/233 on both looks), the
zoom 「3.2×」 left of it; a column of icons on the left (filters, poses, light, settings), a strip of thumbnails at the
bottom, five icons at the top right; no text near the shutter, no Android dialog. The back arrow led back to the HUD.

Never seen: anything after the shutter (upstream's PC client shows a taken mark at the bottom right and a delete
button at the bottom left; the phone's has not been seen). So the first version stops by design right after the one
tap: it saves the next frames, ends the run (realm.end_run: no later task starts from an unseen screen) and sends
nothing more. What follows is fitted from those frames.

The photo is recorded per game account before the tap (RECORD_NAME, claim_records.PendingRecord): a record written on
the current game day means today's photo was taken (or its tap may have gone out), and no second shutter is pressed
that day; a record of an earlier game day is cleared before today's photo. A record that cannot be written refuses
the tap (RecordError); one taken back only when the input count proves nothing went down.
"""
from __future__ import annotations

import numpy as np

from android import actions, claim_records, pages

TITLE = "大喵相机"
SHUTTER = "MaaNikki_Android_PhotoShutter"  # ColorMatch on the disk's inscribed square; its box is the tap target
SHUTTER_CENTRE = (1193, 363)
SHUTTER_INNER = 32  # radius of the disk's inside on both looks (the disk itself reaches 38-40)
SHUTTER_GREY_P5 = 185  # 5th percentile of the inside's grey: device frames 2026-12-10 >= 200 (BGR ~213/220/223)
SHUTTER_GREY_STD = 14  # its spread (a flat disk; text, a dimming popup edge or a hand over it spread it)
SHUTTER_CLEAR = (1143, 313, 100, 100)  # no text may be read over the shutter and its rim (OCR)
OPEN_WAIT = 6  # seconds from the camera icon's tap to the ready camera page
AFTER_FRAMES = 3  # frames saved after the shutter
AFTER_STEP = .8  # seconds between them
RECORD_NAME = "photo_record.json"
KEY = "photo"
RECORD_BROKEN = ("拍照的安卓记录（数据目录里的 config/android/accounts/<账号>/photo_record.json）读不出或写不进，"
                 "为免多拍，没有按快门")

_YY, _XX = np.mgrid[-SHUTTER_INNER:SHUTTER_INNER + 1, -SHUTTER_INNER:SHUTTER_INNER + 1]
_INSIDE = np.hypot(_XX, _YY) <= SHUTTER_INNER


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
    """The camera page ready for the shutter on this frame: read_screen's page titled exactly TITLE (its back arrow
    lit; the 重复登录提醒, quit dialog and modal checks ran and found nothing), the shutter lit and matched in place,
    nothing text-like over it, and no forbidden word anywhere on the frame (the shared full-frame OCR)."""
    if not pages.is_exactly(screen, TITLE) or not shutter_lit(frame):
        return False
    found = recognize(SHUTTER)
    if found is None or not actions._hit(found) or not actions._near(actions._box(found), [*SHUTTER_CENTRE, 1, 1]):
        return False
    forbidden = recognize(pages.FORBIDDEN)
    if forbidden is None or actions._hit(forbidden):
        return False
    return text_over_shutter(recognize) is None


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
        or pages.is_exactly(screen, TITLE),
        OPEN_WAIT, fade=pages.FADE_ALLOWANCE)


def take(rt, root, binding, sent_inputs) -> bool | None:
    """Today's one photo for the account ``binding`` (told on the HUD, which the run is on): True when today's photo
    was already recorded (nothing sent), None when the run stopped, Stop otherwise; after the shutter it is always the
    designed Stop for now (the run ended: end_run). ``sent_inputs()``: the process's input count
    (claim_records.sent_inputs)."""
    record = PhotoRecord(root, binding)
    if today_done(record, rt):
        rt.log("拍照：这个游戏账号今天（游戏日）已经拍过一张照片（或者按过快门还没确认），这次不再拍。")
        return True
    if open_camera(rt) is None or rt.stopped:
        return None
    if not binding.valid(rt):
        raise Stop("开始时认出游戏账号之后焦点变过，没法确认还是同一个账号，没有按快门")
    before = sent_inputs()
    record.mark(KEY)  # RecordError: no tap
    sent = False
    try:
        if not pages.tap_on_page(rt, TITLE, SHUTTER, accept=accept, retry=False, exact=True, delay=1.0):
            return None
        sent = True
        frames = []
        for index in range(AFTER_FRAMES):
            if index:
                rt.pause(AFTER_STEP)
            _screen, frame, _recognize = pages.screen_now(rt)
            frames.append(frame)
    finally:
        now = sent_inputs()
        if sent or now is None or before is None or now != before:
            end_run(rt)  # the shutter went out, or may have: no later task starts from what follows it
        else:
            claim_records.take_back_if_unsent(before, now, lambda: record.clear(KEY))
    raise Stop("按了一次快门（照片会存进相册，不会删除）；按快门之后的画面还没在设备上见过，按设计停在这里，"
               "这一轮后面的任务不再开始，没有再点任何东西；请在游戏里看一下", frames)


def end_run(rt) -> None:
    """realm.end_run (here, so that the tests can see it)."""
    from android.realm import end_run as end
    end(rt)
