"""奇迹之冠巅峰赛 (MaaNikki_Android_Crown) on the Android client: the season's free claims only (the orchestrator,
2026-12-08: the page part of upstream's agent/daily/crown.py; the challenge enters the arena scene and is never
started here, nor 「领取奖励」 by a door, nor 晶石兑换).

HUD (the game account told) -> 奇想日历: the 巅峰赛 stars (尚未解锁: skip) -> HUD -> 美鸭梨 -> 「奇迹之冠」 -> the mode
page (the 搭配赛 arena, tapped above its label) -> the 搭配赛 page (the 巅峰赛 icon tab) -> the 巅峰赛 page; the game
reopens the last of these it showed, so each is recognised by itself (2026-12-09: straight to the 巅峰赛 page).
- the 巅峰赛速报 layer over it (NEVER SEEN on the phone; upstream's places): one 「领取奖励」 tap, the 「恭喜获得」
  layer closed as the mail claim closes it, the 巅峰赛 page back;
- the gift icon above 「赛事嘉奖」 -> the list 「献予胜者的嘉奖」: every visible row ticked -> all claimed; a lit row
  (NEVER SEEN; upstream's gift glyph) -> one tap on it, the layer closed, the list read again; anything else stops
  with the frame saved;
- the list closed by its corner star, the page's back arrow to the HUD.
Fitted on the device on 12-08 19:15-19:21 and 12-09 23:56 (the pages, the icons, the list with every row ticked, the
star). Each claim is recorded per account before its tap (CrownRecord) as the mail claim is, never sent twice before
it was seen to land. Every page tap goes through pages.tap_on_page with the realm danger words around the point; a
速报 row refuses every page tap."""
from __future__ import annotations

import re

from android import actions, claim_records, pages, realm, reward_layer, screen_rows
from android.claim_records import RecordError

NAME = "奇迹之冠巅峰赛"
CALENDAR = realm.CALENDAR
MENU = "美鸭梨"
CROWN = "奇迹之冠"  # the crown pages' titles start so (upstream reads 「奇迹之冠搭配赛」, 「奇迹之冠巅峰赛」 as titles)
TARGET_STARS = 12  # upstream CrownTargetStars' default; the challenge that would raise the stars is not done here

# Recognition nodes (resource_android/pipeline/android_crown.json).
MENU_CROWN = "MaaNikki_Android_MenuCrown"  # OCR 「奇迹之冠」 on the 美鸭梨 menu (upstream MaaNikki_Crown_Open)
MATCH_LABEL = "MaaNikki_Android_CrownMatchLabel"  # OCR 「奇迹之冠搭配赛」 on the mode page (upstream MatchOpen's label)
SUMMIT_TAB = "MaaNikki_Android_CrownSummitTab"  # the 巅峰赛 icon tab, unselected (a template cut from 12-08 19:16)
AWARD_ICON = "MaaNikki_Android_CrownAwardIcon"  # the 赛事嘉奖 gift icon (a template cut from 12-08 19:18)
NODES = (MENU_CROWN, MATCH_LABEL, SUMMIT_TAB, AWARD_ICON)
LABELS = {MENU_CROWN: "奇迹之冠", MATCH_LABEL: "奇迹之冠搭配赛"}
# Upstream taps the arena above the 搭配赛 label: the tap goes MATCH_RISE px above the label's top at its centre.
MATCH_RISE = 90
# The 巅峰赛速报 layer: a 速报 row anywhere refuses every page tap; the layer itself (NEVER SEEN on the phone) by
# upstream's places: 「巅峰赛速报」 in [480,145,320,90], 「领取奖励」 in [540,475,200,60].
REPORT = re.compile("速报")
REPORT_TITLE, REPORT_TITLE_ROI = "巅峰赛速报", (480, 145, 320, 90)
REPORT_CLAIM, REPORT_CLAIM_ROI = "领取奖励", (540, 475, 200, 60)
# The three crown pages are all titled 奇迹之冠; the 搭配赛 and 巅峰赛 pages tell themselves apart by the subtitle
# (12-08/12-09: 「西西亚·奇迹之冠搭配赛」 / 「西西亚·奇迹之冠巅峰赛」 at [216,78,313,29], once also 「亚·奇迹之冠巅峰赛」
# at [260,76]) and the 巅峰赛 page by its doors (「第7场」 [341,263], 「第8场」 [730,290]).
SUBTITLE_BAND = (180, 60, 400, 50)
MATCH_SUBTITLE, SUMMIT_SUBTITLE = re.compile("奇迹之冠搭配赛"), re.compile("奇迹之冠巅峰赛")
DOOR = re.compile(r"^第\d{1,2}场$")
AWARD_CAPTION, CAPTION_BELOW = "赛事嘉奖", 30  # the gift icon's caption: its top within 30 px under the icon
# The 赛事嘉奖 list (12-08 19:19, 12-09 23:56): an unknown screen with 「献予胜者的嘉奖」 at [522,143,182,33].
AWARD_TITLE = re.compile("赛事嘉奖|献予胜者的嘉奖")
AWARD_TITLE_BAND = 230
LIST_TITLE, LIST_TITLE_PLACE, LIST_TOLERANCE = "献予胜者的嘉奖", (522, 143, 182, 33), 24
# Its rows (3, 6, 9 stars fully visible; 12 in the bottom fade): the tick circle's bright pixels in TICK_COLUMN
# (x, w) of each ROW_BANDS (top, height): 221, 221, 246 on 12-09 (12-08 alike), the faded fourth row 54.
ROW_BANDS = ((225, 35), (333, 35), (440, 38))
TICK_COLUMN, TICK_BRIGHT, TICK_MIN = (860, 120), 215, 150
# A lit row (NEVER SEEN on the phone): upstream's gift glyph (claim_awards: the white glyph within HSV GIFT_WHITE,
# TM_CCOEFF_NORMED), searched in the row's button column GIFT_COLUMN (x, w); GIFT_SLACK px between the two tap frames.
GIFT_TEMPLATE = "game/ui/buttonmiracrownrewardget.png"
GIFT_WHITE = ((0, 0, 210), (180, 50, 255))
GIFT_COLUMN, GIFT_THRESHOLD, GIFT_SLACK = (800, 200), .9, 6
MAX_CLAIMS = 4  # the visible rows and the faded one
# The list closes by the ×-shaped star at the panel's top-right corner (12-08 19:21, 12-09 23:56).
CLOSE_POINT, CLOSE_BOX, CLOSE_BRIGHT, CLOSE_MIN, CLOSE_CLEAR = (1064, 130), (1040, 106, 50, 50), 215, 40, 40
LAYER_WAIT = 5
# Per game account: a claim sent and not seen to land (CrownRecord).
PENDING_NAME, REPORT_KEY, AWARD_KEY = "crown_pending.json", "report", "award"
AWARD_UNSEEN = (f"点了赛事嘉奖的领取按钮之后 {LAYER_WAIT} 秒内没有出现奖励层，可能领到了也可能没有；请在游戏里打开巅峰赛的"
                "赛事嘉奖看一下，没领到就手动领取一次。之后的运行读到列表每一行都已领取之前，不会再点赛事嘉奖的领取按钮")
PENDING_BROKEN = ("巅峰赛的安卓领取记录（数据目录里的 config/android/accounts/<账号>/crown_pending.json）读不出或写不进去；"
                  "确认游戏里速报和赛事嘉奖领到没有之后，删掉这个文件就会重置")

# The calendar card's 巅峰赛 row (2026-12-06 frame): the label 「巅峰赛」 at [890,334,71,28], its stars 「24/24」 at
# [1064,337,88,28] on the same row. A stars row: N/24 (upstream parse_progress: total 24; OCR may attach the
# decorative star, 「*21/24」), its box right of the label (x from STARS_X) and its middle within STARS_ROW_DY of the
# label's. One value read in several rows is one reading (risk 720: 12-12 the row read 「*24/24」 in one ROW_RECT and
# 「24/24」 in the other on every calendar frame after the first two); two different values refuse. 「尚未解锁」 centred in the card with no 搭配赛 or 巅峰赛 row: locked (upstream read_progress).
SUMMIT_ROW_LABEL = "巅峰赛"
STARS = re.compile(r"^[^\d]{0,2}(\d{1,2})[/／](\d{2})$")
STARS_X, STARS_ROW_DY = 1000, 14
CARD_BAND = (580, 280, 680, 140)  # x, y, w, h of the card (the rows and its 「奇迹之冠」 heading)
LOCKED = re.compile("尚未解锁|未解锁")


def _middle_y(box) -> float:
    return box[1] + box[3] / 2


def read_progress(screen, recognize):
    """The 奇想日历 frame's 巅峰赛 stars: ``(current, total)``, ``"locked"``, or None when not read on this frame (not
    the calendar, the label or its stars not read, two different stars values, or a count above the total)."""
    if not pages.is_exactly(screen, CALENDAR):
        return None
    rows = screen_rows.frame_rows(recognize)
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
    found = set()
    for text, box, _every in rows:
        match = STARS.match(text)
        if match and box[0] >= STARS_X and abs(_middle_y(box) - _middle_y(label)) <= STARS_ROW_DY:
            found.add((int(match.group(1)), int(match.group(2))))
    if len(found) != 1:
        return None
    current, total = found.pop()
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
    label = LABELS[node]

    def accept(frame, recognize):
        result = recognize(node)
        if not actions._hit(result) or reward_layer.layer_evidence(recognize):
            return False
        target = actions._box(result)
        rows = screen_rows.frame_rows(recognize)
        if not rows or screen_rows.in_uid_corner(target):
            return False
        if any(screen_rows.DIALOG_BUTTON.match(row[0]) or REPORT.search(row[0]) for row in rows):
            return False
        own = [row for row in rows if row[0] == label and any(screen_rows.same_block(box, target) for box in row[2])]
        if len(own) != 1:
            return False
        arounds = [target] + ([_point_box(match_aim(frame, recognize, target))] if node == MATCH_LABEL else [])
        for around in arounds:
            word = realm.danger_near(rows, around, own)
            if word:
                raise pages.GuardRefusal(pages.GUARD_TAP, frame, word)
        return True
    return accept


def _inside(box, roi) -> bool:
    return roi[0] <= box[0] and roi[1] <= box[1] and box[0] + box[2] <= roi[0] + roi[2] \
        and box[1] + box[3] <= roi[1] + roi[3]


def _crown_page(screen, _frame=None, _recognize=None) -> bool:
    return pages.is_page(screen, CROWN)


def _subtitle(rows, pattern) -> bool:
    x, y, w, h = SUBTITLE_BAND
    return any(pattern.search(text) and x <= box[0] < x + w and y <= box[1] < y + h for text, box, _every in rows)


def mode_page(screen, recognize) -> bool:
    """The 奇迹之冠 mode page: the page titled exactly 奇迹之冠 with the 搭配赛 label (MATCH_LABEL) read."""
    return pages.is_exactly(screen, CROWN) and actions._hit(recognize(MATCH_LABEL))


def match_page(screen, recognize) -> bool:
    """The 搭配赛 page (12-08 survey): titled exactly 奇迹之冠, its subtitle 「…奇迹之冠搭配赛」 in SUBTITLE_BAND, the
    巅峰赛 icon tab matched (SUMMIT_TAB, unselected)."""
    if not pages.is_exactly(screen, CROWN) or not actions._hit(recognize(SUMMIT_TAB)):
        return False
    rows = screen_rows.frame_rows(recognize)
    return bool(rows) and _subtitle(rows, MATCH_SUBTITLE) and not _subtitle(rows, SUMMIT_SUBTITLE)


def award_icon(recognize, rows):
    """The 赛事嘉奖 gift icon's box (AWARD_ICON) with its caption 「赛事嘉奖」 read once right under it (the caption's top
    within CAPTION_BELOW px of the icon's bottom, its centre within the icon's width), or None."""
    found = recognize(AWARD_ICON)
    if not actions._hit(found):
        return None
    x, y, w, h = actions._box(found)
    captions = [row[1] for row in rows if row[0] == AWARD_CAPTION]
    if len(captions) != 1 or not (0 <= captions[0][1] - (y + h) <= CAPTION_BELOW
                                  and x <= captions[0][0] + captions[0][2] / 2 <= x + w):
        return None
    return [x, y, w, h]


def summit_page(screen, recognize) -> bool:
    """The 巅峰赛 page, by itself (the game reopens it directly when it was the last tab: 2026-12-09 23:56): titled
    exactly 奇迹之冠, its subtitle 「…奇迹之冠巅峰赛」 in SUBTITLE_BAND (not 「…搭配赛」), a door row (「第N场」), the
    赛事嘉奖 icon with its caption under it (award_icon); no reward layer, no 速报 row."""
    if not pages.is_exactly(screen, CROWN) or reward_layer.layer_evidence(recognize):
        return False
    rows = screen_rows.frame_rows(recognize)
    if not rows or any(REPORT.search(row[0]) for row in rows):
        return False
    return _subtitle(rows, SUMMIT_SUBTITLE) and not _subtitle(rows, MATCH_SUBTITLE) \
        and any(DOOR.match(row[0]) for row in rows) and award_icon(recognize, rows) is not None


def _near_clear(frame, recognize, around):
    """The shared checks of an icon tap frame: the whole frame read, no dialog button or 速报 row, no reward layer; as
    the guard (GuardRefusal) a REALM_DANGER row or a shared forbidden word within the margin of ``around``."""
    rows = screen_rows.frame_rows(recognize)
    if not rows or reward_layer.layer_evidence(recognize):
        return False
    if any(screen_rows.DIALOG_BUTTON.match(row[0]) or REPORT.search(row[0]) for row in rows):
        return False
    word = pages._forbidden_near(recognize, around) or realm.danger_near(rows, around)
    if word:
        raise pages.GuardRefusal(pages.GUARD_TAP, frame, word)
    return True


def tab_accept(frame, recognize) -> bool:
    """tap_on_page's ``accept`` for the 巅峰赛 icon tab on one tap frame: the 搭配赛 page (match_page) and the checks
    around the matched icon (_near_clear)."""
    found = recognize(SUMMIT_TAB)
    return actions._hit(found) and _near_clear(frame, recognize, actions._box(found))


def icon_aim(_frame, _recognize, box):
    """tap_on_page's ``aim`` for the 赛事嘉奖 icon: its centre (a tap on the caption does nothing: 12-08 19:18)."""
    x, y, w, h = box
    return x + (w - 1) // 2, y + (h - 1) // 2


def icon_accept(frame, recognize) -> bool:
    """tap_on_page's ``accept`` for the 赛事嘉奖 icon on one tap frame: the 巅峰赛 page's subtitle and a door (the 搭配赛
    page has its own gift icon and caption at the same place: 12-08 19:17), the caption under the icon (award_icon)
    and the checks around its centre (_near_clear: the 晶石兑换 caption ends 49 px above the point, 「领取奖励」 by a
    door never near)."""
    rows = screen_rows.frame_rows(recognize)
    if not rows or not _subtitle(rows, SUMMIT_SUBTITLE) or _subtitle(rows, MATCH_SUBTITLE) \
            or not any(DOOR.match(row[0]) for row in rows):
        return False
    box = award_icon(recognize, rows or [])
    if box is None:
        return False
    point = icon_aim(frame, recognize, box)
    return _near_clear(frame, recognize, [point[0], point[1], 1, 1])


def award_list(screen, recognize) -> bool:
    """The 赛事嘉奖 list: its title (AWARD_TITLE) read in the top band, no reward layer, no 速报."""
    rows = screen_rows.frame_rows(recognize)
    if rows is None or reward_layer.layer_evidence(recognize):
        return False
    return any(AWARD_TITLE.search(text) and box[1] < AWARD_TITLE_BAND for text, box, _every in rows) \
        and not any(REPORT.search(text) for text, _box, _every in rows)


def list_in_place(screen, recognize) -> bool:
    """award_list with the list's own title 「献予胜者的嘉奖」 read exactly once within LIST_TOLERANCE of LIST_TITLE_PLACE,
    read_screen calling the frame neither the HUD, a page, the quit dialog nor the 重复登录提醒, and no dialog button."""
    if screen is None or screen.kind in ("hud", "page", "quit_dialog", actions.DUPLICATE_LOGIN_KIND):
        return False
    if actions.duplicate_login(recognize) is not False or not award_list(screen, recognize):
        return False
    rows = screen_rows.frame_rows(recognize)
    if any(screen_rows.DIALOG_BUTTON.match(row[0]) for row in rows):
        return False
    titles = [row for row in rows if row[0] == LIST_TITLE]
    return len(titles) == 1 and all(screen_rows.at(box, LIST_TITLE_PLACE, LIST_TOLERANCE) for box in titles[0][2])


def _bright(frame, box, level) -> int:
    import cv2
    x, y, w, h = box
    grey = cv2.cvtColor(frame[y:y + h, x:x + w], cv2.COLOR_BGR2GRAY)
    return int((grey > level).sum())


def gift_point(frame, band):
    """Where upstream's lit gift glyph (buttonmiracrownrewardget.png, its white glyph: HSV within GIFT_WHITE, matched
    by TM_CCOEFF_NORMED on the masks as upstream's claim_awards does) matches at GIFT_THRESHOLD or more inside the
    row's button column ``band`` (x, y, w, h), as the glyph's centre; None otherwise. NEVER SEEN on the phone: the
    glyph is upstream's PC template, unscaled (the phone's 1280x720 layout matched the PC's on the calendar and the
    realm pages); a lit row whose glyph does not match stops the task (row_states: None)."""
    import cv2
    template = _gift_template()
    if template is None or frame is None:
        return None
    x, y, w, h = band
    crop = frame[y:y + h, x:x + w]
    if crop.shape[0] < template.shape[0] or crop.shape[1] < template.shape[1]:
        return None
    low, high = GIFT_WHITE
    mask = cv2.inRange(cv2.cvtColor(crop, cv2.COLOR_BGR2HSV), low, high)
    scores = cv2.matchTemplate(mask, template, cv2.TM_CCOEFF_NORMED)
    _min, best, _loc, (bx, by) = cv2.minMaxLoc(scores)
    if not best >= GIFT_THRESHOLD:  # NaN on a flat mask: no match
        return None
    return x + bx + template.shape[1] // 2, y + by + template.shape[0] // 2


_GIFT = []


def _gift_template():
    import cv2
    from pathlib import Path
    if not _GIFT:
        path = Path(__file__).resolve().parents[2] / "resource" / "image" / GIFT_TEMPLATE
        image = cv2.imread(str(path)) if path.is_file() else None
        low, high = GIFT_WHITE
        _GIFT.append(None if image is None else cv2.inRange(cv2.cvtColor(image, cv2.COLOR_BGR2HSV), low, high))
    return _GIFT[0]


def row_states(frame):
    """Each fully visible row of the list (ROW_BANDS, top to bottom): "ticked" (the tick's bright pixels, grey above
    TICK_BRIGHT, at least TICK_MIN in the row's TICK_COLUMN: 221-246 on the 12-08 and 12-09 frames, the faded fourth
    row 54), ("lit", point) (no tick and upstream's gift glyph matched in the row's GIFT_COLUMN: gift_point), or None
    (neither, or both: a look never seen)."""
    states = []
    for top, height in ROW_BANDS:
        x, w = TICK_COLUMN
        ticked = _bright(frame, (x, top, w, height), TICK_BRIGHT) >= TICK_MIN
        gx, gw = GIFT_COLUMN
        gift = gift_point(frame, (gx, top, gw, height))
        states.append("ticked" if ticked and gift is None else ("lit", gift) if gift is not None and not ticked
                      else None)
    return states


def tap_label(rt, page_prefix, node, *, exact=False):
    """One guarded label tap (label_guard on both tap frames, no retry); a refusing tap frame of the same page with
    nothing contrary on it (the label not read yet) is decided again within realm.OPEN_WAIT."""
    aim = match_aim if node == MATCH_LABEL else None
    accept = label_guard(node)
    return _tap(rt, page_prefix, node, accept, aim, exact)


def _tap(rt, page_prefix, node, accept, aim, exact):
    def unsettled(screen, frame, recognize):
        on = pages.is_exactly(screen, page_prefix) if exact else pages.is_page(screen, page_prefix)
        if not on or reward_layer.layer_evidence(recognize):
            return False
        rows = screen_rows.frame_rows(recognize)
        return rows is not None and not any(screen_rows.DIALOG_BUTTON.match(row[0]) or REPORT.search(row[0])
                                            for row in rows)
    return pages.until_settled(rt, lambda: pages.tap_on_page(
        rt, page_prefix, node, accept=accept, retry=False, exact=exact, aim=aim), unsettled, realm.OPEN_WAIT)


def stars(rt):
    """HUD -> 奇想日历 -> the 巅峰赛 stars read the same on two frames -> back to the HUD. The value, or None."""
    if not pages.tap_shortcut(rt, "calendar") or rt.stopped:
        return None
    if realm.wait(rt, "打开奇想日历", screen_rows.titled(CALENDAR), lambda s, f, r: s is not None and s.kind == "hud") is None:
        return None
    read = realm.settled(rt, "奇想日历上巅峰赛的星数", lambda s, f, r: read_progress(s, r))
    if read is None or rt.stopped:
        return None
    if not pages.to_hud(rt, single=True, accept=lambda _t, _f, r: not reward_layer.layer_evidence(r)) or rt.stopped:
        return None
    return read[0]


def _summit_or_report(s, f, r):
    return summit_page(s, r) or report_target(s, r) is not None


def open_summit(rt):
    """HUD -> 美鸭梨 -> 奇迹之冠 -> (the mode page: the 搭配赛 arena) -> (the 搭配赛 page: the 巅峰赛 tab) -> the 巅峰赛
    page, recognised by itself (summit_page) whichever of these the game reopens; or the 巅峰赛速报 layer over it
    (report_target). ``(screen, frame, recognize)`` of that frame, or None."""
    if not pages.tap_duck(rt, check=lambda _screen, recognize: not reward_layer.layer_evidence(recognize)):
        return None
    if pages.wait_screen(rt, "打开美鸭梨菜单", screen_rows.titled(MENU),
                         lambda s, f, r: s.kind == "hud" or pages.half_read(s), 5, fade=pages.FADE_ALLOWANCE) is None:
        return None
    if not tap_label(rt, MENU, MENU_CROWN, exact=True) or rt.stopped:
        return None
    seen = realm.wait(rt, "打开奇迹之冠", lambda s, f, r: mode_page(s, r) or match_page(s, r) or _summit_or_report(s, f, r),
                      lambda s, f, r: pages.is_exactly(s, MENU) or _crown_page(s))
    if seen is None or rt.stopped:
        return None
    if mode_page(seen[0], seen[2]):
        if not tap_label(rt, CROWN, MATCH_LABEL, exact=True) or rt.stopped:
            return None
        seen = realm.wait(rt, "打开搭配赛", lambda s, f, r: match_page(s, r) or _summit_or_report(s, f, r), _crown_page)
        if seen is None or rt.stopped:
            return None
    if match_page(seen[0], seen[2]):
        if not _tap(rt, CROWN, SUMMIT_TAB, tab_accept, None, True) or rt.stopped:
            return None
        seen = realm.wait(rt, "打开巅峰赛", _summit_or_report, _crown_page)
    return None if seen is None or rt.stopped else seen


# ---- the 巅峰赛速报 layer (NEVER SEEN on the phone: upstream's places) ----

def report_target(screen, recognize):
    """The 「领取奖励」 button's box on the 巅峰赛速报 layer, recognised by itself (upstream MaaNikki_Crown_ReportReady:
    the title 「巅峰赛速报」 within REPORT_TITLE_ROI and 「领取奖励」 within REPORT_CLAIM_ROI, both read exactly once on the
    whole frame), or None. NEVER SEEN on the phone: upstream's PC places. Refused too: read_screen calling the frame
    the HUD, the quit dialog or the 重复登录提醒 (or that check not run), a reward layer, a dialog button, an offer word
    anywhere (realm.TRIAL_OFFER), a shared forbidden word, another REALM_DANGER row within the margin of the button."""
    if screen is None or screen.kind in ("hud", "quit_dialog", actions.DUPLICATE_LOGIN_KIND):
        return None
    if actions.duplicate_login(recognize) is not False or reward_layer.layer_evidence(recognize):
        return None
    rows = screen_rows.frame_rows(recognize)
    if not rows or any(screen_rows.DIALOG_BUTTON.match(row[0]) or realm.TRIAL_OFFER.search(row[0]) for row in rows):
        return None
    titles = [row for row in rows if row[0] == REPORT_TITLE]
    claims = [row for row in rows if row[0] == REPORT_CLAIM]
    if len(titles) != 1 or len(claims) != 1 or not all(_inside(box, REPORT_TITLE_ROI) for box in titles[0][2]) \
            or not all(_inside(box, REPORT_CLAIM_ROI) for box in claims[0][2]):
        return None
    box = claims[0][1]
    if pages._forbidden_near(recognize, box) or realm.danger_near(rows, box, [claims[0]]):
        return None
    return list(box)


class CrownRecord(claim_records.PendingRecord):
    """The 速报 claim (REPORT_KEY) or a 赛事嘉奖 row's claim (AWARD_KEY) sent for one game account and not seen to land
    since (claim_records.PendingRecord): written before the tap, taken back only when the input count proves nothing
    went down, cleared when the 巅峰赛 page reads without the layer (REPORT_KEY) or the list reads every visible row
    ticked (AWARD_KEY)."""

    def __init__(self, root, binding):
        super().__init__(root, binding, PENDING_NAME, (REPORT_KEY, AWARD_KEY), PENDING_BROKEN)


def data_root():
    from android.paths import DATA_ROOT
    return DATA_ROOT


def sent_inputs():
    return claim_records.sent_inputs()


def _claim(rt, told, key, what, tap):
    """``tap()`` (one guarded tap) for ``told``'s record ``key``, written first: Stop when the account was not told or
    its binding no longer holds, or the key is still recorded (no second claim before the first was seen to land)."""
    from android import account
    if not isinstance(told, account.Binding):
        raise realm.Stop(f"{account.refusal(told)}，不知道是哪个账号的领取记录，没有点{what}", list(told.frames))
    if not told.valid(rt):
        raise realm.Stop(f"开始时认出游戏账号之后焦点变过，没法确认还是同一个账号，没有点{what}", [])
    record = CrownRecord(data_root(), told)
    if key in record.keys():
        raise realm.Stop(f"之前点过一次{what}，之后没有看到它领到；为免重复，这次没有再点。如果其实没有领到，请在游戏里手动领取一次", [])
    record.mark(key)
    before = sent_inputs()
    try:
        sent = tap()
    except BaseException:
        claim_records.take_back_if_unsent(before, sent_inputs(), lambda: record.clear(key))
        raise
    if not sent:
        claim_records.take_back_if_unsent(before, sent_inputs(), lambda: record.clear(key))
    return sent


def _close_reward(rt, told, what, back, bare=True):
    """After a claim: the 「恭喜获得」 layer (mailbox.is_claim_layer) within LAYER_WAIT, closed with one tap at
    redeem.DISMISS_POINT as the mail claim closes it (both tap frames: the layer, nothing read around the point, its
    pixels plain, no input strip, the account still told), then ``back(screen, recognize)`` within LAYER_WAIT. A frame
    that already reads ``back`` (no layer shown) is taken as it is when ``bare``; else (a 赛事嘉奖 row, as upstream's
    reward_popup) it is waited through, and no layer by LAYER_WAIT stops (AWARD_UNSEEN, risk 729). Else: Stop."""
    from android import mailbox, redeem
    try:
        found = pages.wait_screen(rt, f"点了{what}之后等奖励层", lambda s, f, r: mailbox.is_claim_layer(s, r) or (
            bare and back(s, r)), lambda s, f, r: report_target(s, r) is not None or pages.fading(s, r) or (
            not bare and back(s, r)), LAYER_WAIT)
    except pages.FrameMismatch as error:  # the list still there at the end of the wait: no layer seen
        raise realm.Stop(AWARD_UNSEEN, [error.frame]) if not bare and back(error.screen, error.recognize) else error
    if found is None or rt.stopped:
        return None
    if not mailbox.is_claim_layer(found[0], found[2]):  # a re-read that disagrees: not bare, a stop (the record kept)
        if not bare:
            raise realm.Stop(AWARD_UNSEEN, [found[1]])
        return found

    def accept(screen, recognize):
        return mailbox.is_claim_layer(screen, recognize) and mailbox.blank_at_point(recognize) and told.valid(rt)
    if not pages.until_settled(rt, lambda: pages.tap_on_layer(rt, f"{what}之后的「恭喜获得」奖励层", accept, redeem.DISMISS_POINT,
                                           verify=lambda frame: not redeem.strip_open(frame)
                                           and mailbox.point_plain(frame)),
            lambda s, f, r: mailbox.partial_layer(s, r) and told.valid(rt), pages.SETTLE_LOOK) or rt.stopped:
        return None
    seen = pages.wait_screen(rt, f"关掉{what}的奖励层之后", lambda s, f, r: back(s, r),
                             lambda s, f, r: mailbox.is_claim_layer(s, r) or pages.fading(s, r), LAYER_WAIT)
    return None if seen is None or rt.stopped else seen


def claim_report(rt, told, seen):
    """The 巅峰赛速报 layer on ``seen``: one tap on 「领取奖励」 (report_target on both tap frames), the reward layer
    closed, the 巅峰赛 page back (summit_page): its frame tuple, or None. NEVER SEEN on the phone."""
    from android import touch_point
    box = report_target(seen[0], seen[2])
    if box is None:
        raise realm.Stop("巅峰赛页面上的「巅峰赛速报」认不全（安卓上还没见过这个弹层），什么都没点", [seen[1]])

    def locate(screen, recognize):
        found = report_target(screen, recognize)
        return touch_point(found) if found is not None and told.valid(rt) else None
    rt.log(f"{NAME}：巅峰赛页面弹出了「巅峰赛速报」，领取一次奖励（安卓上第一次见到这个弹层，照上游的流程点）。")
    sent = _claim(rt, told, REPORT_KEY, "「巅峰赛速报」的「领取奖励」", lambda: pages.tap_on_layer(
        rt, "「巅峰赛速报」（领取奖励）", lambda s, r: locate(s, r) is not None, touch_point(box), locate=locate))
    if not sent or rt.stopped:
        return None
    back = _close_reward(rt, told, "「巅峰赛速报」的「领取奖励」", summit_page)
    if back is None:
        return None
    CrownRecord(data_root(), told).clear(REPORT_KEY)
    return back


# ---- the 赛事嘉奖 list ----

def open_list(rt):
    """The 巅峰赛 page's gift icon (icon_accept on both tap frames) -> the list in place: its frame tuple, or None."""
    if not _tap(rt, CROWN, AWARD_ICON, icon_accept, icon_aim, True) or rt.stopped:
        return None
    seen = realm.wait(rt, "打开赛事嘉奖", lambda s, f, r: list_in_place(s, r), lambda s, f, r: summit_page(s, r))
    return None if seen is None or rt.stopped else seen


def read_rows(rt):
    """The list's rows read the same on two frames (row_states; both frames list_in_place): the states, frame tuple."""
    def read(screen, frame, recognize):
        return row_states(frame) if list_in_place(screen, recognize) else None
    found = realm.settled(rt, "赛事嘉奖列表的每一行", read,
                          key=lambda states: tuple(s if isinstance(s, str) or s is None else s[0] for s in states))
    return found


def claim_row(rt, told, point):
    """One lit row's gift button at ``point`` (NEVER SEEN): tap_on_layer on two frames that both show the list in
    place with a lit row at ``point`` (within GIFT_SLACK), no shared forbidden word or REALM_DANGER row near it; the
    reward layer closed; the list back. Its frame tuple, or None."""
    def locate(screen, recognize, frame=None):
        return point if told.valid(rt) else None

    def accept(screen, recognize):
        return list_in_place(screen, recognize) and told.valid(rt)

    def verify(frame):
        return any(isinstance(state, tuple) and abs(state[1][0] - point[0]) <= GIFT_SLACK
                   and abs(state[1][1] - point[1]) <= GIFT_SLACK for state in row_states(frame))

    def guard(screen, recognize):
        rows = screen_rows.frame_rows(recognize)
        if rows is None:
            return "检查不了要点的地方附近有没有危险按钮"
        box = [point[0], point[1], 1, 1]
        return pages._forbidden_near(recognize, box) or realm.danger_near(rows, box)
    rt.log(f"{NAME}：赛事嘉奖列表里有一行可以领取，领取一次（安卓上第一次见到可领取的行，照上游的流程点）。")
    sent = _claim(rt, told, AWARD_KEY, "赛事嘉奖的领取按钮", lambda: pages.tap_on_layer(
        rt, "赛事嘉奖列表（领取一行）", accept, tuple(point), verify=verify, guard=guard))
    if not sent or rt.stopped:
        return None
    return _close_reward(rt, told, "赛事嘉奖的领取按钮", list_in_place, bare=False)


def close_list(rt):
    """The ×-shaped star at the panel's top-right corner (12-08 19:21; the blank beside the panel does not close it):
    one tap at CLOSE_POINT on two frames showing the list in place with the star's bright pixels in CLOSE_BOX and no
    text read within CLOSE_CLEAR px of the point; then the 巅峰赛 page."""
    def accept(screen, recognize):
        if not list_in_place(screen, recognize):
            return False
        rows = screen_rows.frame_rows(recognize)
        x, y = CLOSE_POINT
        return not any(screen_rows.distance((x, y), box) < CLOSE_CLEAR for row in rows for box in row[2])

    def verify(frame):
        return _bright(frame, CLOSE_BOX, CLOSE_BRIGHT) >= CLOSE_MIN
    if not pages.tap_on_layer(rt, "赛事嘉奖列表（右上角的关闭星）", accept, CLOSE_POINT, verify=verify) or rt.stopped:
        return False
    return realm.wait(rt, "关掉赛事嘉奖", lambda s, f, r: summit_page(s, r), lambda s, f, r: list_in_place(s, r)) \
        is not None and not rt.stopped


def awards(rt, told):
    """The list: every visible row ticked -> "done" (an AWARD_KEY recorded is cleared: it landed); a lit row -> one
    claim, the list read again (at most MAX_CLAIMS); anything else stops with the frame. Returns the claims made, or
    None when the run stopped."""
    from android import account
    claimed = 0
    while True:
        found = read_rows(rt)
        if found is None or rt.stopped:
            return None
        states, frame = found
        if all(state == "ticked" for state in states):
            if isinstance(told, account.Binding) and told.valid(rt):
                record = CrownRecord(data_root(), told)
                if record.path.exists():
                    record.clear(AWARD_KEY)
            return claimed
        lit = next((state for state in states if isinstance(state, tuple)), None)
        if lit is None or any(state is None for state in states):
            raise realm.Stop("赛事嘉奖列表里有认不出的行（既不是已领的勾，也不是认得的领取按钮；安卓上还没见过），什么都没点", [frame])
        if claimed >= MAX_CLAIMS:
            raise realm.Stop(f"赛事嘉奖已经领了 {claimed} 次，列表里还有可领取的行，没有再点", [frame])
        if claim_row(rt, told, lit[1]) is None or rt.stopped:
            return None
        claimed += 1
        if isinstance(told, account.Binding):
            CrownRecord(data_root(), told).clear(AWARD_KEY)  # the list is back: the claim's layer came and went


def flow(rt) -> bool:
    from android import account
    rejected = []
    if not pages.to_hud(rt, single=True, rejected=lambda frame, reason: rejected.append((frame, reason))):
        if rejected and not rt.stopped:
            raise realm.Stop(f"开始前没能回到大世界：{rejected[0][1]}", [rejected[0][0]])
        return False
    try:
        told = account.identify(rt)
    except account.Unidentified as error:
        told = error  # only a claim needs it: reading the list does not
    if told is None or rt.stopped:
        return False
    progress = stars(rt)
    if progress is None or rt.stopped:
        return False
    if progress == "locked":
        rt.log(f"{NAME}尚未解锁，本次跳过。")
        return True
    current, total = progress
    seen = open_summit(rt)
    if seen is None or rt.stopped:
        return False
    report = False
    if not summit_page(seen[0], seen[2]):
        seen = claim_report(rt, told, seen)
        if seen is None or rt.stopped:
            return False
        report = True
    elif isinstance(told, account.Binding) and told.valid(rt):
        record = CrownRecord(data_root(), told)
        if record.path.exists():
            record.clear(REPORT_KEY)  # the page reads without the layer: a recorded 速报 claim landed
    if open_list(rt) is None:
        return False
    claimed = awards(rt, told)
    if claimed is None or rt.stopped:
        return False
    if not close_list(rt):
        return False
    if not pages.to_hud(rt, single=True, accept=lambda _t, _f, r: not reward_layer.layer_evidence(r)) or rt.stopped:
        return False
    done = "领取了「巅峰赛速报」的奖励；" if report else ""
    awards_text = f"领取了 {claimed} 次赛事嘉奖，现在都已领完" if claimed else "赛事嘉奖都已领完"
    below = f"（不到目标 {TARGET_STARS} 星；安卓上不挑战，挑战要进赛场）" if current < TARGET_STARS else ""
    rt.log(f"{NAME}：本期 {current}/{total} 星{below}。{done}{awards_text}，已回到大世界。")
    return True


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
