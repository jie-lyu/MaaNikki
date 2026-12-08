"""奇迹之冠巅峰赛 (MaaNikki_Crown) on the Android client: the season's free claims only (the orchestrator, 2026-12-08:
the page part of upstream's agent/daily/crown.py; the challenge enters the arena scene and is never started here).

Upstream's flow (Crown.run_crown, rewards, claim_awards): the 奇想日历 card's 巅峰赛 stars (read_progress; "尚未解锁":
skip); at or above the target (CrownTargetStars, default 12) straight to the claims, below it a challenge first
(choose_door, 开始挑战, the arena, a forward walk of up to 12 s: none of that here, nor 「领取奖励」 on the summit page,
which upstream taps only on the way into a challenge, nor 晶石兑换, behind upstream's own off switch); the 美鸭梨 menu
-> 「奇迹之冠」 -> the mode page -> the 搭配赛 arena (tapped above its label) -> the 巅峰赛 tab -> a 「巅峰赛速报」 layer
claimed once (领取奖励) and its 「恭喜获得」 closed -> 「赛事嘉奖」 -> each lit gift button claimed one at a time (the reward
popup closed, the list back) until none -> back.

What the phone has shown (1280x720, game 3.0.1): the 美鸭梨 menu with 「奇迹之冠」 at ~[461,349,85,22] (84 saved menu
frames); 奇想日历 (2026-12-06 17:34) with the 奇迹之冠 card: 「奇迹之冠」 [602,410,118,33], 「巅峰赛9天11小时后刷新」
[598,375,244,30], the rows 搭配赛 [890,292] 131/135 [1098,296], 巅峰赛 [890,334] 24/24 [1064,337,88,28], 争锋赛 [892,373]
米 0/70 [1114,374]. Never seen: the mode page, the 搭配赛 and 巅峰赛 pages, the 速报 layer, the 赛事嘉奖 list. Their
places below are upstream's PC ones (the phone's 1280x720 layout matched the PC's on the calendar and the realm
pages) until the survey's frames are fitted: REPORT_FITTED and CLAIM_FITTED stay False until then, and the task stops
with the frame saved on the 速报 layer and reports the 赛事嘉奖 list without claiming.

Every tap is pages.tap_on_page (decided and confirmed on fresh frames; the shared forbidden words) with label_guard
on both tap frames: no reward layer, no dialog button, no 速报 row anywhere, the label's own row, and no REALM_DANGER
row (开始挑战, 兑换, 领取, 前往, 购买, ...) within pages.FORBIDDEN_MARGIN of the label (and of the point above it for the
搭配赛 arena). Anything not recognised stops with its frame saved and sends nothing more.
"""
from __future__ import annotations

import re

from android import actions, pages, realm
from android.claim_records import RecordError

NAME = "奇迹之冠巅峰赛"
CALENDAR = realm.CALENDAR
MENU = "美鸭梨"
CROWN = "奇迹之冠"  # the crown pages' titles start so (upstream reads 「奇迹之冠搭配赛」, 「奇迹之冠巅峰赛」 as titles)
TARGET_STARS = 12  # upstream CrownTargetStars' default; the challenge that would raise the stars is not done here

# Recognition nodes (resource_android/pipeline/android_crown.json): OCR expecting the whole label.
MENU_CROWN = "MaaNikki_Android_MenuCrown"  # upstream MaaNikki_Crown_Open (roi [91,176,587,395])
MATCH_LABEL = "MaaNikki_Android_CrownMatchLabel"  # upstream MaaNikki_Crown_MatchOpen's label
SUMMIT_TAB = "MaaNikki_Android_CrownSummitTab"  # upstream MaaNikki_Crown_SummitTab (a template on PC)
AWARD_ENTRY = "MaaNikki_Android_CrownAwardEntry"  # upstream ButtonMiraCrownAward (an icon on PC; caption assumed)
NODES = (MENU_CROWN, MATCH_LABEL, SUMMIT_TAB, AWARD_ENTRY)
LABELS = {MENU_CROWN: "奇迹之冠", MATCH_LABEL: "奇迹之冠搭配赛", SUMMIT_TAB: "巅峰赛", AWARD_ENTRY: "赛事嘉奖"}
# Upstream taps the arena above the 搭配赛 label (target (240,300) over the label's roi [180,380,340,100]): the tap
# goes MATCH_RISE px above the label's top at its centre (the probe's CROWN_MATCH_RISE).
MATCH_RISE = 90
# The 巅峰赛速报 layer (upstream MaaNikki_Crown_ReportTitle 「巅峰赛速报」): a 速报 row anywhere refuses every label tap.
REPORT = re.compile("速报")
# The 赛事嘉奖 list's title (upstream: 「赛事嘉奖|献予胜者的嘉奖」 within [0,0,1280,230]).
AWARD_TITLE = re.compile("赛事嘉奖|献予胜者的嘉奖")
AWARD_TITLE_BAND = 230
REPORT_FITTED = False  # the 速报 claim: not written until its frames are fitted (the task stops there)
CLAIM_FITTED = False  # the gift buttons: not written until the list's frames are fitted (the list is reported)

# The calendar card's 巅峰赛 row (2026-12-06 frame): the label 「巅峰赛」 at [890,334,71,28], its stars 「24/24」 at
# [1064,337,88,28] on the same row. A stars row: N/24 (upstream parse_progress: total 24; OCR may attach the
# decorative star, 「*21/24」), its box right of the label (x from STARS_X) and its middle within STARS_ROW_DY of the
# label's. 「尚未解锁」 centred in the card with no 搭配赛 or 巅峰赛 row: locked (upstream read_progress).
SUMMIT_ROW_LABEL = "巅峰赛"
STARS = re.compile(r"^[^\d]{0,2}(\d{1,2})[/／](\d{2})$")
STARS_X, STARS_ROW_DY = 1000, 14
CARD_BAND = (580, 280, 680, 140)  # x, y, w, h of the card (the rows and its 「奇迹之冠」 heading)
LOCKED = re.compile("尚未解锁|未解锁")


def _middle_y(box) -> float:
    return box[1] + box[3] / 2


def read_progress(screen, recognize):
    """The 奇想日历 frame's 巅峰赛 stars: ``(current, total)``, ``"locked"``, or None when not read on this frame (not
    the calendar, the label or its stars not read, two stars rows, or a count above the total)."""
    if not pages.is_exactly(screen, CALENDAR):
        return None
    rows = realm.frame_rows(recognize)
    if rows is None:
        return None
    labels = [row for row in rows if row[0] == SUMMIT_ROW_LABEL]
    x, y, w, h = CARD_BAND
    in_card = [row for row in rows if x <= row[1][0] < x + w and y <= _middle_y(row[1]) < y + h]
    if not labels:
        if any(LOCKED.search(row[0]) for row in in_card) and not any("搭配赛" in row[0] for row in in_card):
            return "locked"
        return None
    if len(labels) != 1:
        return None
    label = labels[0][1]
    found = []
    for text, box, _every in rows:
        match = STARS.match(text)
        if match and box[0] >= STARS_X and abs(_middle_y(box) - _middle_y(label)) <= STARS_ROW_DY:
            found.append((int(match.group(1)), int(match.group(2))))
    if len(found) != 1:
        return None
    current, total = found[0]
    return (current, total) if 0 <= current <= total == 24 else None


def match_aim(_frame, _recognize, box):
    """tap_on_page's ``aim`` for the 搭配赛 label: MATCH_RISE px above its top, at its centre."""
    x, y, w, _h = box
    return x + (w - 1) // 2, max(0, y - MATCH_RISE)


def _point_box(point):
    return [int(point[0]), int(point[1]), 1, 1]


def label_guard(node):
    """tap_on_page's ``accept`` for a crown label ``node`` on one tap frame: no reward layer; the frame's rows read and
    not empty; no dialog button (取消, 确认, 确定 as a whole row) and no 速报 row anywhere; the label's own row exactly
    LABELS[node], once; and, as the guard (GuardRefusal with the frame), no REALM_DANGER row within
    pages.FORBIDDEN_MARGIN of the label, nor (the 搭配赛 arena) of the point above it."""
    from android import dig
    label = LABELS[node]

    def accept(frame, recognize):
        result = recognize(node)
        if not actions._hit(result) or dig.layer_evidence(recognize):
            return False
        target = actions._box(result)
        rows = realm.frame_rows(recognize)
        if not rows or realm.in_uid_corner(target):
            return False
        if any(realm.DIALOG_BUTTON.match(row[0]) or REPORT.search(row[0]) for row in rows):
            return False
        own = [row for row in rows if row[0] == label and any(realm._same_block(box, target) for box in row[2])]
        if len(own) != 1:
            return False
        arounds = [target] + ([_point_box(match_aim(frame, recognize, target))] if node == MATCH_LABEL else [])
        for around in arounds:
            word = realm.danger_near(rows, around, own)
            if word:
                raise pages.GuardRefusal(pages.GUARD_TAP, frame, word)
        return True
    return accept


def _crown_page(screen, _frame=None, _recognize=None) -> bool:
    return pages.is_page(screen, CROWN)


def _has(node):
    return lambda screen, frame, recognize: _crown_page(screen) and actions._hit(recognize(node))


def _report_layer(recognize) -> bool:
    rows = realm.frame_rows(recognize)
    return rows is not None and any(REPORT.search(row[0]) for row in rows)


def award_list(screen, recognize) -> bool:
    """The 赛事嘉奖 list: its title (AWARD_TITLE) read in the top band, no reward layer, no 速报."""
    from android import dig
    rows = realm.frame_rows(recognize)
    if rows is None or dig.layer_evidence(recognize):
        return False
    return any(AWARD_TITLE.search(text) and box[1] < AWARD_TITLE_BAND for text, box, _every in rows) \
        and not any(REPORT.search(text) for text, _box, _every in rows)


def tap_label(rt, page_prefix, node, *, exact=False):
    """One guarded label tap (label_guard on both tap frames, no retry); a refusing tap frame of the same page with
    nothing contrary on it (the label not read yet) is decided again within realm.OPEN_WAIT."""
    aim = match_aim if node == MATCH_LABEL else None

    def unsettled(screen, frame, recognize):
        on = pages.is_exactly(screen, page_prefix) if exact else pages.is_page(screen, page_prefix)
        if not on or realm._layer(recognize):
            return False
        rows = realm.frame_rows(recognize)
        return rows is not None and not any(realm.DIALOG_BUTTON.match(row[0]) or REPORT.search(row[0])
                                            for row in rows)
    return pages.until_settled(rt, lambda: pages.tap_on_page(
        rt, page_prefix, node, accept=label_guard(node), retry=False, exact=exact, aim=aim), unsettled,
        realm.OPEN_WAIT)


def stars(rt):
    """HUD -> 奇想日历 -> the 巅峰赛 stars read the same on two frames -> back to the HUD. The value, or None."""
    if not pages.tap_shortcut(rt, "calendar") or rt.stopped:
        return None
    if realm.wait(rt, "打开奇想日历", realm._titled(CALENDAR), lambda s, f, r: s is not None and s.kind == "hud") is None:
        return None
    read = realm.settled(rt, "奇想日历上巅峰赛的星数", lambda s, f, r: read_progress(s, r))
    if read is None or rt.stopped:
        return None
    if not pages.to_hud(rt, single=True, accept=lambda _t, _f, r: not realm._layer(r)) or rt.stopped:
        return None
    return read[0]


def open_awards(rt):
    """HUD -> 美鸭梨 -> 奇迹之冠 -> (the mode page: the 搭配赛 arena) -> 巅峰赛 -> 赛事嘉奖: the list's frame, or None.
    The 速报 layer stops (REPORT_FITTED) with its frame."""
    if not pages.tap_duck(rt, check=lambda _screen, recognize: not realm._layer(recognize)):
        return None
    if pages.wait_screen(rt, "打开美鸭梨菜单", realm._titled(MENU),
                         lambda s, f, r: s.kind == "hud" or pages.half_read(s), 5, fade=pages.FADE_ALLOWANCE) is None:
        return None
    if not tap_label(rt, MENU, MENU_CROWN, exact=True) or rt.stopped:
        return None
    # The mode page (the 搭配赛 label) or the 搭配赛 page itself (its 巅峰赛 tab): upstream's EntryReady.
    seen = realm.wait(rt, "打开奇迹之冠", lambda s, f, r: _has(MATCH_LABEL)(s, f, r) or _has(SUMMIT_TAB)(s, f, r),
                      lambda s, f, r: pages.is_exactly(s, MENU) or _crown_page(s))
    if seen is None or rt.stopped:
        return None
    if not actions._hit(seen[2](SUMMIT_TAB)):
        if not tap_label(rt, CROWN, MATCH_LABEL) or rt.stopped:
            return None
        if realm.wait(rt, "打开搭配赛", _has(SUMMIT_TAB), _crown_page) is None or rt.stopped:
            return None
    if not tap_label(rt, CROWN, SUMMIT_TAB) or rt.stopped:
        return None
    seen = realm.wait(rt, "打开巅峰赛", lambda s, f, r: _has(AWARD_ENTRY)(s, f, r) or _report_layer(r),
                      lambda s, f, r: _crown_page(s) and not _report_layer(r))
    if seen is None or rt.stopped:
        return None
    if _report_layer(seen[2]):
        if not REPORT_FITTED:
            raise realm.Stop("巅峰赛页面弹出了「巅峰赛速报」，领取速报的点击还没按手机画面拟合，什么都没点", [seen[1]])
    if not tap_label(rt, CROWN, AWARD_ENTRY) or rt.stopped:
        return None
    seen = realm.wait(rt, "打开赛事嘉奖", lambda s, f, r: award_list(s, r), lambda s, f, r: _has(AWARD_ENTRY)(s, f, r))
    return None if seen is None or rt.stopped else seen[1]


def flow(rt) -> bool:
    rejected = []
    if not pages.to_hud(rt, single=True, rejected=lambda frame, reason: rejected.append((frame, reason))):
        if rejected and not rt.stopped:
            raise realm.Stop(f"开始前没能回到大世界：{rejected[0][1]}", [rejected[0][0]])
        return False
    progress = stars(rt)
    if progress is None or rt.stopped:
        return False
    if progress == "locked":
        rt.log(f"{NAME}尚未解锁，本次跳过。")
        return True
    current, total = progress
    if current < TARGET_STARS:
        rt.log(f"{NAME}：本期 {current}/{total} 星，不到目标 {TARGET_STARS} 星；安卓上不挑战（会进赛场），只领已经能领的嘉奖。")
    frame = open_awards(rt)
    if frame is None or rt.stopped:
        return False
    if not CLAIM_FITTED:
        rt.diagnostic("android_crown_awards", "赛事嘉奖列表（领取还没按手机画面拟合，没有点）", image=frame)
        if not pages.to_hud(rt, single=True, accept=lambda _t, _f, r: not realm._layer(r)) or rt.stopped:
            return False
        rt.log(f"{NAME}：本期 {current}/{total} 星。打开了赛事嘉奖列表；领取还没按手机画面拟合，这次没有领，已回到大世界。")
        return True
    raise realm.Stop("赛事嘉奖的领取还没写", [frame])


def run(rt) -> bool:
    from navigation.models import NavigationError
    rt.log(f"{NAME}（安卓）：读取本期星数，打开赛事嘉奖。")
    try:
        return bool(flow(rt)) and not rt.stopped
    except realm.Stop as error:
        for index, frame in enumerate(error.frames):
            rt.diagnostic(f"android_crown_stop_{index}", str(error), image=frame)
        fail(rt, str(error))
    except pages.FrameMismatch as error:
        rt.diagnostic("android_crown_stop_0", str(error), image=error.frame)
        fail(rt, str(error))
    except (pages.GuardRefusal, actions.ScreenUnrecognised, NavigationError) as error:
        frame = getattr(error, "frame", None)
        if frame is not None:
            rt.diagnostic("android_crown_stop_0", pages.diagnostic_reason(error), image=frame)
        fail(rt, str(error))
    except RecordError as error:
        fail(rt, str(error))
    return False


def fail(rt, reason) -> bool:
    from android.device import android_user_stop
    if not rt.stopped and not android_user_stop():
        rt.log(f"{NAME}：{reason}，本项未完成。")
    return False
