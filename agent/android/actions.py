"""Named game actions on the Android client, as taps decided on recognised, focus-confirmed frames.

The phone client has no keyboard shortcuts. A named action becomes at most one tap, chosen from what is positively
recognised on one frame and confirmed again on a fresh frame right before it is sent (the tap carries that fresh
frame as its source; docs/android-support-plan.md decisions 2 and 7):

- the 退出游戏 confirmation is a guard: whenever it is seen, the only tap is its 取消, whatever was asked;
- a modal (a dialog with the game's four-point close mark at its top-right corner) is closed by that mark only
  when it is positively identified as one whose mark has been seen to close it (the 兑换码 modal); any other
  modal, or one that cannot be identified, gets no tap;
- ``menu`` opens the 美鸭梨 menu and only on the open-world HUD (duck icon); ``leave`` leaves the current screen: a
  modal by its close mark, a page by its top-left back arrow, and on the HUD there is nothing to leave;
- ``map`` taps the minimap, and the HUD shortcuts (商城, 奇迹之旅, 奇想日历, 换装) tap the icon above their label, found
  by OCR on the label row, only on the HUD; the HUD layout can be customised, so there is no fallback position:
  a label that cannot be read refuses the action (共鸣, the gacha, sits between them);
- ``camera`` taps the camera icon right of the minimap (拍照; no label), only on the HUD, only where its own icon shows
  at its fixed place (camera_exposed); the camera page itself is the photo task's (page track lead 49, 2026-12-10);
- anything else (an unrecognised screen, a known screen where the action means nothing) sends nothing.

The open-world HUD and a page each need text read by OCR as well as their icon (the shortcut labels; the page title
beside the arrow), so a failing OCR engine, which reports ordinary misses, cannot turn the quit confirmation (the
duck still shows behind it) into the HUD. Their icon must also be at full brightness: every dialog dims what is
behind it, so a dialog that is not recognised at all still keeps the HUD and pages from being recognised.

Game 3.0 added an undimmed banner across the top of the screen (upstream agent/daily/tutorial.py: 「检测到您在该引导停留
过长时间，是否跳过该引导？」 with a grey × and a pink ✓), where the HUD taps land (the shortcuts at y about 40, the duck).
Until the 3.0 phone layout is surveyed, a frame on which OCR reads that banner's wording anywhere in the top strip
(TOP_BANNER_ROI) is not the HUD, on the deciding and on the confirming frame alike, so nothing is tapped under it.
A banner or icon layer without that wording still leaves the HUD recognised, so the duck (``menu``) and the shortcuts
are tapped only when the control itself is positively exposed on both frames (duck_exposed, shortcut_exposed: its own
icon in place, its label in place, no other text in either box, not dimmed; plan risk 158). ``map`` (the minimap) is
not covered by that check yet.

The game's 「重复登录提醒」 (the account was logged in on another client and the emulator's session is disconnected; device
session 3f, 2026-12-01: over the dimmed 商城 page, its title in the header bar, its ✕ where the 兑换奖励 modal's is) is
checked first on every frame read_screen classifies (DUPLICATE_LOGIN: OCR of 重复登录 in the dialog's header bar, clear
of both UID areas). Recognised, it is its own kind, "duplicate_login": plan_tap refuses every action on it, and the
task layer (pages.screen_now) stops the task on it at once with that frame, sending nothing more. Its ✕ and its 确认
are never tapped: whether the other login was the user's own is for the user to judge in the game.

BACK (KEYCODE_BACK) is never sent: in the open world it opens the quit confirmation and on a dropdown it closes the
whole settings page, and every screen it would close here has a tappable close of its own.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

QUIT_TITLE = "MaaNikki_Android_QuitDialog"
QUIT_CANCEL = "MaaNikki_Android_QuitCancel"
MODAL_CLOSE = "MaaNikki_Android_ModalClose"
REDEEM_TITLE = "MaaNikki_Android_RedeemModal"
DUPLICATE_LOGIN = "MaaNikki_Android_DuplicateLogin"
HUD_DUCK = "MaaNikki_Android_HudDuck"
HUD_DUCK_LIT = "MaaNikki_Android_HudDuckLit"
BACK_ARROW = "MaaNikki_Android_BackArrow"
BACK_ARROW_LIT = "MaaNikki_Android_BackArrowLit"
HUD_LABEL = "MaaNikki_Android_HudLabel"
PAGE_TITLE = "MaaNikki_Android_PageTitle"
DUCK_EXPOSED = "MaaNikki_Android_DuckExposed"
ICON_LIT = "MaaNikki_Android_IconLit"
EXPOSED_TEXT = "MaaNikki_Android_ExposedText"

# Observed on BlueStacks Air at 1280x720 (phase A survey): the big map opened from the minimap at (160,105).
MINIMAP = [130, 75, 60, 60]

HUD_SHORTCUTS = {"shop": "商城", "monthly": "奇迹之旅", "calendar": "奇想日历", "dress": "换装"}
ACTIONS = frozenset({"menu", "leave", "map", "camera", *HUD_SHORTCUTS})
ACTION_NAMES = {"menu": "打开美鸭梨菜单", "leave": "离开当前页面", "map": "地图", "camera": "拍照", **HUD_SHORTCUTS}
# THE HUD label row: each label under the shortcut icons and its x centre on the 1280x720 frame, as on the saved frames
# of the account they came from (single-label OCR boxes: 商城 656.5, 共鸣 727, 任务 1078, 设计图 1152, 换装 1222; the
# middle four, always read as one row, at the same spacing). Another account's HUD may show other labels: this is the
# one place to extend; HUD_ROW_TEXT, pages.HUD_LABELS and move.LABEL_CENTRES all come from it.
HUD_LABEL_ROW = (("商城", 656.5), ("共鸣", 727.0), ("奇迹之旅", 797.0), ("活动大厅", 868.0), ("奇想日历", 938.0),
                 ("无限之心", 1008.0), ("任务", 1078.0), ("设计图", 1152.0), ("换装", 1222.0))
HUD_ROW_TEXT = "|".join(label for label, _x in HUD_LABEL_ROW)

# The label row under the HUD shortcut icons. OCR reads the densely packed labels as one box, so each label is
# looked for in narrow overlapping windows; the windows that read it must agree on where it is.
LABEL_ROW = (600, 55, 680, 40)
LABEL_WINDOW = 90
LABEL_STEP = 10
LABEL_AGREEMENT = 25
ICON_ABOVE_LABEL = 15
# How far a target may move between the deciding frame and the confirming frame.
CONFIRM_TOLERANCE = 8
# The duck is a fixed HUD element: its verified tap point may move at most this much between the deciding and the
# confirming frame (review: a duck "moving" 8 px let the sent point fall outside the artwork checked on the deciding
# frame, and the danger-word box drift past the guarded one).
DUCK_STILL = 2

# Safe-stop until the 3.0 re-survey: game 3.0's skip-tutorial banner sits in the top strip over the HUD (on PC its text
# is at [350,4,520,52] and its ✓ about 65 px right of the text). Its phone position is not surveyed, so the whole width
# of the strip every HUD tap lands in (the duck, the shortcut icons and their labels) is read; the HUD's own labels
# contain none of these words. Plain alternatives only (no character classes: the pattern is matched on UTF-8 text).
# Upstream's pink-✓ colour test is not used here: the phone HUD's own notification dots fall in that colour range in
# this strip on every saved 2.x HUD frame (about 1,000-1,500 such pixels), so it could not tell the banner apart.
TOP_BANNER_ROI = [0, 0, 1280, 100]
TOP_BANNER_TEXT = "引导|引導|跳过|跳過|路过|停留|是否"

# The positive check that the control a HUD tap aims at is exposed (plan risk 158): an undimmed banner or icon layer
# with no known wording over the HUD still leaves the duck lit and the label row readable, so before the duck or a
# shortcut is tapped, on the deciding and on the confirming frame alike, the control itself must show:
#   1. its own icon, by a template in a tight region at its place (a shortcut's just above its label as located on
#      that frame; the duck's in its corner). The templates are cut from a game 3.0 frame and keep only the icon's
#      own bright pixels (the scene shows through around it); the badge corner (the red dot of every 3.0 shortcut,
#      the duck's gift bubble), 商城's 「2ND」 quarter and the duck's eyes (they open when it animates) are pure green,
#      which TemplateMatch's green_mask ignores. 奇迹之旅's icon has two looks (its lower middle differs; the 2.x frames
#      alternate between them, every HUD frame of 2026-12-05 from 02:24 on shows the second, which scores 0.80-0.90 on
#      the first template): its node lists a second template cut from a 2026-12-05 frame with the same green pixels, at
#      the same threshold, the best-scoring box of either template taken (order_by Score: Codex p7-fit review round
#      1); across the top band (y < 100) of the 1,124 saved frames neither template scores above 0.70 more than 6 px
#      from the icon's own place;
#   2. its label read in place (shortcuts; _label_read);
#   3. no other text in the icon box or the label box (_icon_text, _label_text);
#   4. the icon at full brightness (a dialog's dim layer; ICON_LIT, per shortcut count; HUD_DUCK_LIT for the duck);
#   5. the tap point on verified artwork (review r1): the point tapped is the centre of a 20x16 tap region of the
#      matched icon (in the upper icon, clear of the badge corners), and that region must match the icon's own
#      unmasked pixels absolutely (method 10001, 1 - normalised squared difference, 0.995: a 10% darkening scores
#      0.989-0.992, an opaque patch over the point far less) and keep its tan (yellow for the duck) pixels (TAP_TINT,
#      HUD_DUCK_LIT: a white veil takes their saturation), so a badge, tab or translucent layer over the point refuses
#      even where normalised correlation over the whole icon does not see it.
# Scenery (page track lead 22, 2026-12-05): the icons are partly translucent and their edges anti-aliased into the
# scene, so a template pixel cut where the scene shows through follows the scenery, not the icon. On device slot 1 the
# 奇想日历 tap region (its first four columns are the book's left edge) scored 0.9936-0.9945 on a light, textured wall
# and every tap was refused for 40 minutes, while columns 5-19 differed by 0.0-0.5 levels. The tap templates of 商城,
# 奇迹之旅 and 奇想日历 and 奇想日历's icon template therefore keep only the icon's own opaque pixels: those whose 95th-
# percentile deviation from the template over about 1,000 undimmed HUD frames (dark to light scenery, 2.x and 3.0) is
# at most 6 levels; the rest are pure green (masked). The checks and thresholds are unchanged; a 10% darkening still
# scores at most 0.990 on every frame. Masks derived from the older frames alone pass every later one (min 0.9999).
# 换装's templates are unchanged: masked the same way, its icon (mostly a white dress over a translucent bow) let a
# light grey bar over its upper half through (plan risk 306).
ICON_SIZE = 50  # the shortcut templates: 50x50, the icon's top 51 px above its label's OCR box
ICON_TOP_ABOVE_LABEL = 51
ICON_SLACK_X, ICON_SLACK_Y = 12, 8  # how far the icon may sit from that place (the label centre jitters by OCR)
TAP_SIZE = (20, 16)  # the tap region's width and height; the tap point is its centre
TAP_SLACK = 0  # the tap region is anchored exactly to the matched icon (review p1-exposed r2: no search)
TAP_TINT = "MaaNikki_Android_TapTint"


@dataclass(frozen=True)
class Icon:
    node: str  # the TemplateMatch node of the icon
    lit: int  # ICON_LIT pixels the matched box needs (half the fewest seen on the 3.0 and 2.11 frames)
    tap: str  # the TemplateMatch node (method 10001) of the tap region, cut from the icon template
    tap_at: tuple  # the tap region's top-left corner relative to the matched icon
    tint: int  # TAP_TINT pixels (or HUD_DUCK_LIT's, for the duck) the tap region needs (about 60% of the fewest seen)
    corners: tuple = ((36, 0, 14, 22),)  # boxes relative to the matched icon whose text is ignored: badges


SHORTCUT_ICONS = {"shop": Icon("MaaNikki_Android_ShopIcon", 380, "MaaNikki_Android_ShopTap", (14, 12), 40,
                               ((36, 0, 14, 22), (20, 28, 30, 22))),
                  "monthly": Icon("MaaNikki_Android_MonthlyIcon", 340, "MaaNikki_Android_MonthlyTap", (16, 7), 90),
                  "calendar": Icon("MaaNikki_Android_CalendarIcon", 500, "MaaNikki_Android_CalendarTap", (3, 13), 110),
                  "dress": Icon("MaaNikki_Android_DressIcon", 290, "MaaNikki_Android_DressTap", (15, 13), 46)}
DUCK = Icon(DUCK_EXPOSED, 0, "MaaNikki_Android_DuckTap", (30, 32), 35, ((36, 0, 18, 24),))  # lit: HUD_DUCK_LIT's own
DUCK_CORNERS = DUCK.corners  # the duck's gift bubble, relative to its 54x54 box
# The camera icon (拍照) right of the minimap, page track lead 49 (2026-12-10): a cat-shaped camera with no label and no
# badge seen. Over the 2,685 saved HUD frames where it was found near its place (29 directories, 2.x and 3.0, dark to
# light scenery) its best match was always at (261, 20): a fixed element, like the duck. Its ring, its eye hole and the
# edges of its ears are translucent (the scene shows through), so both templates keep only the pixels whose 95th-
# percentile deviation from the median icon over those frames is at most 6 levels (648 of 48x42; the rest pure green):
# the masked icon scores at least 0.995 on every one of them. The tap region (20x16 at (13, 18): the tan lens and the
# white body around it, centre (284, 46)) scores 0.9986-1.0 there, at most 0.9895 when 10% darker; its TAP_TINT pixels
# number at least 53 (32 required: about 60%). ICON_LIT over the icon box: at least 845 undimmed (422 required: half),
# at most 519 at 80% brightness and 0 at 70%.
CAMERA = Icon("MaaNikki_Android_CameraIcon", 422, "MaaNikki_Android_CameraTap", (13, 18), 32, ())
CAMERA_BOX = (261, 20, 48, 42)  # the icon's place (the template's box) on every saved HUD frame
CAMERA_STILL = DUCK_STILL  # a fixed element: its tap point may not move between the two frames
CORNER_SHARE = 0.6  # a text block counts as a badge's when this share of its box lies in a badge corner
LABEL_EDGE = 6  # a clipped glyph of a neighbouring label: within this many pixels of the label window's side
# How long a confirmed HUD or page tap stays valid: from the request of the confirming capture to the dispatch's last
# check under the input lock (Runtime._dispatch_touch). Past it nothing is sent and the caller decides again on fresh
# frames. Measured offline on saved frames (docs/android-support-plan.md, the exposed-control entry): the confirming
# frame's recognition (read_screen, confirm_tap, the forbidden-word check) took at most 0.33 s on the 3.0 frames and
# 0.48 s on the 2.11 ones; the gzip capture takes 0.23-0.28 s on the device and the dispatch's intent write and focus
# query a few tenths more: about 1 s, with half again as margin. An expiry only means deciding again.
# Device session 3 (2026-12-01): through the runner the 奇迹之旅 shortcut expired on all three attempts (no focus
# change): a capture took about 0.33 s and the shortcut's confirming side (read_screen, confirm_tap with the exposed-
# control OCR, the guard) about 1.3 s more over the agent's IPC, about 1.6-1.7 s in all; the duck path fitted. 3.0 s,
# as the survey probe uses, keeps a decision bounded to one confirming frame with margin. Since then a shortcut's
# confirming frame runs confirm_shortcut instead of read_screen and confirm_tap; the runner's performance JSON records
# that side, for attempts that reach the dispatch call, as "confirm.shortcut", and the time from the confirming
# capture's request to the dispatch's last check as "confirm.elapsed" (Runtime._dispatch_touch).
# Device session 3b (2026-12-01, 429aa2ff, 奇迹之旅 through the runner): the shortcut confirmed on its first attempt;
# confirm.elapsed over the run's five taps (the shortcut, two tab taps, two claim taps; page taps still read the whole
# screen on their confirming frame) was 1.37 s on average and 1.42 s at most, captures 0.28 s on average and 0.40 s at
# most, the slowest single recognition 0.13 s. 1.8 s is that worst case with about a quarter again as margin (more than
# the capture's spread plus one slow recognition); it bounds how long a HUD shortcut may stay on screen unseen
# between the confirming frame and the tap (3.0's 「是否跳过该引导」 banner puts its confirm button where 奇迹之旅 is).
# Since 2026-12-08 (the orchestrator, risk 369) this limit and every other decision deadline of the Android runtime
# count from the moment the confirming frame's screencap command is issued (android.device.FrameClock.dispatched),
# after the capture's pre-capture reads (focus, touch, the input lock: ~0.38 s on average on a busy host, 12-08), not
# from the capture call; the numbers did not change. "confirm.elapsed" is now that age at the dispatch's last check
# and "confirm.elapsed_call" the age from the capture call (the old definition).
CONFIRM_DEADLINE_S = 1.8
# How long a confirmed swipe of the weekly gifts (shop.swipe: the list and the column; opt-in through swipe_on_page's
# ``deadline``, every other swipe keeps CONFIRM_DEADLINE_S) stays valid, from its confirming capture's screencap dispatch
# to the dispatch's last check. Device session 3e (2026-12-01, 2d37e9cc, the weekly gifts through the runner): over the
# run's 14 confirmations (the shortcut, the 甄选礼包 tap, one column swipe, 11 list-swipe attempts) confirm.elapsed averaged
# 1.61 s, at most 1.88 s; two list swipes expired before sending. A swipe's confirming frame ran the whole screen read
# (7 recognitions), the forbidden-word OCR once per point and the caller's checks (for the list: the tab, a full-frame
# price OCR): 11 recognitions, three of them full-frame OCR (~125 ms each in an offline replay of the 3e frames, against
# ~60 ms for the whole screen read; 0.42-0.59 s for the list swipe's 11, 0.41 s for the column swipe's 12). Each
# recognition now runs once per frame (pages.once_per_frame): 10 for the list (0.33-0.39 s in the replay), 11 for the
# column (0.31 s). From 3e (capture 0.29 s mean, 0.38 s max; ~0.27 s from the dispatch call to its last check; so
# recognitions on the device took ~2.2x the replay's time) that is ~1.3-1.4 s on average and ~1.55-1.65 s at worst: too
# close to 1.8 s. Those swipes get this limit, about a third above that worst case: each starts on blank background (or
# a dark column gap) checked on both frames, so a late swipe does not press a control the way a late tap would; an
# expiry only decides again. The deadline is passed as Runtime.action's _not_after; since 2026-12-08 "confirm.elapsed"
# is the confirming frame's real age from its screencap's dispatch for a swipe too (until then it was CONFIRM_DEADLINE_S
# minus the margin left, 0.4 s short of the real time); "confirm.swipe" records a swipe's confirming side from the
# capture call to the dispatch call.
SWIPE_CONFIRM_DEADLINE_S = 2.2
NODES = (QUIT_TITLE, QUIT_CANCEL, MODAL_CLOSE, REDEEM_TITLE, DUPLICATE_LOGIN, HUD_DUCK, HUD_DUCK_LIT, BACK_ARROW,
         BACK_ARROW_LIT, HUD_LABEL, PAGE_TITLE, DUCK_EXPOSED, ICON_LIT, EXPOSED_TEXT, TAP_TINT, DUCK.tap,
         CAMERA.node, CAMERA.tap,
         *(icon.node for icon in SHORTCUT_ICONS.values()), *(icon.tap for icon in SHORTCUT_ICONS.values()))


# The 「重复登录提醒」 stop (pages.DuplicateLogin): what the user is told. A fixed text, no OCR, no digits.
DUPLICATE_LOGIN_KIND = "duplicate_login"
DUPLICATE_LOGIN_STOP = ("游戏账号在别处登录，模拟器上的连接已断开，本次没有再操作；"
                        "请先确认是否本人操作，再在游戏里处理这个提示")


class ScreenUnrecognised(Exception):
    """Nothing on the frame was positively recognised as a screen this action may tap on."""


@dataclass(frozen=True)
class Screen:
    kind: str  # "duplicate_login", "quit_dialog", "modal", "hud", "page" or "unknown"
    targets: dict = field(default_factory=dict)
    reason: str = ""
    title: str = ""  # a page's title, the modal's name


@dataclass(frozen=True)
class Plan:
    """The tap for an action: ``target`` (None: nothing to tap, the action is already done), ``key`` naming what
    is tapped (a target of the screen, "minimap" or "label"), and whether the tap is the asked action itself
    (False for the quit guard's 取消 when something else was asked)."""
    target: list | None
    key: str
    completes: bool
    label: str = ""
    window_x: int = 0  # for a shortcut: the centre of the OCR window its target was read in


def _hit(result) -> bool:
    return bool(result is not None and getattr(result, "hit", False) and getattr(result, "box", None))


def _box(result):
    box = getattr(result, "box", None)
    return [int(v) for v in box] if box is not None else None


def _text(result) -> str:
    return str(getattr(getattr(result, "best_result", None), "text", "") or "")


def _cjk(text: str) -> int:
    return sum("一" <= ch <= "鿿" for ch in text)


# read_screen's reasons for a lit HUD duck or a lit back arrow whose text OCR did not read on that frame (pages.half_read).
HUD_TEXT_UNREAD = "看到了大世界的鸭子图标，但读不出快捷栏的文字（文字识别可能不可用）"
TITLE_UNREAD = "看到了返回箭头，但读不出页面标题（文字识别可能不可用）"


# read_screen's reason when the quit dialog's 取消 (or its title alone) is read without the other: the realm's
# 「试炼奖励」 dialog reads so (its 取消 sits where the quit dialog's does), and its commit requires exactly this reason.
CONFIRM_LIKE = "画面上像是有确认框，但不是认得的退出确认框"
# read_screen's last reason: every check ran and found nothing it knows (the dig's 「挖掘产出」 choice reads so).
UNRECOGNISED = "认不出当前画面（既不是大世界也不是带返回箭头的页面）"


def read_screen(recognize) -> Screen:
    """Classify one frame. ``recognize(node, override=None)`` runs a node on that same frame and returns a result
    with ``hit``, ``box`` and ``best_result`` (None when the recognition could not run: the screen is then
    unknown). The 「重复登录提醒」 comes first (duplicate_login): it wins over everything else on the frame."""
    seen = duplicate_login(recognize)
    if seen is None:
        return Screen("unknown", reason="重复登录提醒的检查没能完成")
    if seen:
        return Screen(DUPLICATE_LOGIN_KIND, reason=DUPLICATE_LOGIN_STOP, title="重复登录提醒")
    title, cancel = recognize(QUIT_TITLE), recognize(QUIT_CANCEL)
    if title is None or cancel is None:
        return Screen("unknown", reason="退出确认框的检查没能完成")
    if _hit(title) and _hit(cancel):
        return Screen("quit_dialog", {"cancel": _box(cancel)})
    if _hit(title) or _hit(cancel):
        return Screen("unknown", reason=CONFIRM_LIKE)
    close = recognize(MODAL_CLOSE)
    if close is None:
        return Screen("unknown", reason="弹窗的检查没能完成")
    if _hit(close):
        if _hit(recognize(REDEEM_TITLE)):
            return Screen("modal", {"close": _box(close)}, title="兑换奖励")
        return Screen("unknown", reason="画面上有弹窗，但认不出是哪一个（没有确认过它的关闭按钮）")
    duck, arrow = recognize(HUD_DUCK), recognize(BACK_ARROW)
    if duck is None or arrow is None:
        return Screen("unknown", reason="左上角图标的检查没能完成")
    if _hit(duck) and not _hit(arrow):
        if not _hit(recognize(HUD_DUCK_LIT, {"roi": _box(duck)})):  # the matched icon itself, not a fixed place
            return Screen("unknown", reason="大世界的鸭子图标被压暗了，前面可能有认不出的弹窗")
        if not _hit(recognize(HUD_LABEL, {"expected": HUD_ROW_TEXT})):
            return Screen("unknown", reason=HUD_TEXT_UNREAD)
        banner = top_banner(recognize)
        if banner:
            return Screen("unknown", reason=banner)
        return Screen("hud", {"duck": _box(duck)})
    if _hit(arrow) and not _hit(duck):
        if not _hit(recognize(BACK_ARROW_LIT, {"roi": _box(arrow)})):
            return Screen("unknown", reason="返回箭头被压暗了，前面可能有认不出的弹窗")
        page_title = recognize(PAGE_TITLE)
        if not _hit(page_title) or _cjk(_text(page_title)) < 2:
            return Screen("unknown", reason=TITLE_UNREAD)
        return Screen("page", {"back": _box(arrow)}, title=_text(page_title))
    return Screen("unknown", reason=UNRECOGNISED)


def duplicate_login(recognize):
    """Whether the frame shows the game's 「重复登录提醒」: OCR reads 重复登录 in the dialog's header bar (DUPLICATE_LOGIN;
    one OCR call). None when the check could not run."""
    result = recognize(DUPLICATE_LOGIN)
    return None if result is None else _hit(result)


def top_banner(recognize) -> str:
    """"" when OCR over the top strip (TOP_BANNER_ROI) reads none of the skip-tutorial banner's wording, else why
    nothing may be tapped: the banner seen, or the check not run (one OCR call)."""
    banner = recognize(HUD_LABEL, {"roi": list(TOP_BANNER_ROI), "expected": TOP_BANNER_TEXT})
    if banner is None:
        return "大世界顶部横幅的检查没能完成"
    if _hit(banner):
        return "大世界顶部有像「是否跳过该引导」的横幅，快捷入口的点可能落在横幅上，什么都没点"
    return ""


def _label_roi(label, x):
    """The window about one label wide centred on ``x`` that a label is read in."""
    _x0, y, _width, height = LABEL_ROW
    width = 18 * len(label) + 24
    return [max(0, x - width // 2), y, width, height]


def _label_read(recognize, label, x):
    """``(target, box)`` for ``label`` read in its window centred on ``x``: the tap target above it (the label's
    centre and the icon just above its text) and the OCR box of what the window read, or None when the window does
    not read it."""
    result = recognize(HUD_LABEL, {"roi": _label_roi(label, x), "expected": label})
    text = _text(result)
    if not _hit(result) or label not in text:
        return None
    bx, by, bw, bh = _box(result)
    centre = bx + bw * (text.find(label) + len(label) / 2) / len(text)
    return [round(centre), max(0, by - ICON_ABOVE_LABEL)], [bx, by, bw, bh]


def _label_window(recognize, label, x):
    """The tap target above ``label`` as read in a window about one label wide centred on ``x``, or None when that
    window does not read it."""
    found = _label_read(recognize, label, x)
    return found[0] if found else None


def _blocks(result):
    """Every text block OCR read (text without whitespace, box), whatever it says."""
    rows = list(getattr(result, "filtered_results", None) or [])
    if not rows and _hit(result):
        rows = [getattr(result, "best_result", None)]
    blocks = []
    for row in rows:
        text = re.sub(r"\s", "", str(getattr(row, "text", "") or ""))
        box = getattr(row, "box", None)
        if text and box is not None and len(box) == 4:
            blocks.append((text, [int(v) for v in box]))
    return blocks


def _in_corner(block, box, corners) -> bool:
    """Whether most of a text block lies in one of the badge corners (relative to the icon ``box``)."""
    x, y, w, h = block
    for cx, cy, cw, ch in corners:
        left, top = box[0] + cx, box[1] + cy
        overlap = max(0, min(x + w, left + cw) - max(x, left)) * max(0, min(y + h, top + ch) - max(y, top))
        if overlap >= CORNER_SHARE * max(1, w * h):
            return True
    return False


def _icon_text(recognize, box, corners):
    """None when OCR over the icon ``box`` reads nothing but the icon itself, else what refuses ("check" when OCR
    could not run, "text" for another text block). OCR reads icon art as one glyph on almost every frame (the
    calendar's book as 日, the dress as 衣, the duck's cheek as 2 or C, the cart as SN or 1日; scores up to 0.96 on
    saved frames), so a block is another text only when it is text-like: two or more CJK characters, or three or
    more characters of any kind. A block lying mostly in a badge corner is the badge's (商城's 「2ND」)."""
    result = recognize(EXPOSED_TEXT, {"roi": list(box)})
    if result is None:
        return "check"
    for text, block in _blocks(result):
        if _in_corner(block, box, corners):
            continue
        if len(text) >= 3 or _cjk(text) >= 2:
            return "text"
    return None


def _neighbours(label):
    labels = [name for name, _x in HUD_LABEL_ROW]
    at = labels.index(label) if label in labels else -1
    return at > 0, 0 <= at < len(labels) - 1


def _label_text(recognize, label, x, box, corners):
    """None when OCR over the label's window centred on ``x`` reads nothing but the label (or a part of it), else
    what refuses ("check" or "text"). The labels are packed: the window also catches a glyph of the neighbouring
    label, which OCR reads whole, clipped or as another character (厅 as T or 行), merged into the label's block or on
    its own. So one character at a block's end is the neighbour's when that end of the block touches the window's
    side (LABEL_EDGE) and a neighbouring label exists on that side; everything else must be part of the label. The
    window's top also takes in the bottom of the icon (``box``): a block lying mostly in one of its badge corners
    (商城's 「2ND」 reaches down to the label) is the badge's, as in _icon_text."""
    roi = _label_roi(label, x)
    result = recognize(EXPOSED_TEXT, {"roi": roi})
    if result is None:
        return "check"
    has_left, has_right = _neighbours(label)
    for text, block in _blocks(result):
        if _in_corner(block, box, corners):
            continue
        bx, bw = block[0], block[2]
        left = has_left and bx <= roi[0] + LABEL_EDGE
        right = has_right and bx + bw >= roi[0] + roi[2] - LABEL_EDGE
        candidates = [text]
        if left:
            candidates.append(text[1:])
        if right:
            candidates.append(text[:-1])
        if left and right:
            candidates.append(text[1:-1])
        if not any(part in label for part in candidates):  # "" (only a neighbour's glyph) is in every label
            return "text"
    return None


def _lit(recognize, node, box, count=None):
    override = {"roi": list(box)}
    if count is not None:
        override["count"] = count
    result = recognize(node, override)
    return None if result is None else _hit(result)


def _tap_region(recognize, icon: Icon, box, tint_node):
    """``(point, None)``: the centre of ``icon``'s tap region in the icon matched at ``box``, when that region matches
    the icon's own artwork absolutely and keeps its tint; else ``(None, "check" | "covered" | "tint")``."""
    width, height = TAP_SIZE
    x, y = box[0] + icon.tap_at[0], box[1] + icon.tap_at[1]
    matched = recognize(icon.tap, {"roi": [max(0, x - TAP_SLACK), max(0, y - TAP_SLACK), width + 2 * TAP_SLACK,
                                           height + 2 * TAP_SLACK]})
    if matched is None:
        return None, "check"
    if not _hit(matched):
        return None, "covered"
    region = _box(matched)
    tinted = _lit(recognize, tint_node, region, icon.tint)
    if tinted is None:
        return None, "check"
    if not tinted:
        return None, "tint"
    return [region[0] + region[2] // 2, region[1] + region[3] // 2], None


TAP_REASONS = {"check": "要点的位置的检查没能完成，没有点",
               "covered": "要点的位置和图标对不上（可能有角标、标签页或半透明层盖在上面，或被压暗了），没有点",
               "tint": "要点的位置颜色变淡了（可能有半透明层盖在上面），没有点"}


def shortcut_exposed(recognize, action: str, window_x: int):
    """``(target, None)`` when the HUD shortcut ``action`` is exposed on this frame (its label read in its window
    centred on ``window_x``, its own icon in place above it at full brightness, no other text in either box), else
    ``(None, reason)``: a short reason naming the control, never the OCR'd text."""
    label, icon = HUD_SHORTCUTS[action], SHORTCUT_ICONS[action]
    found = _label_read(recognize, label, window_x)
    if found is None:
        return None, f"「{label}」的标签不在原位，没有点"
    target, (_lx, ly, _lw, _lh) = found
    left, top = target[0] - ICON_SIZE // 2, ly - ICON_TOP_ABOVE_LABEL
    roi = [max(0, left - ICON_SLACK_X), max(0, top - ICON_SLACK_Y), ICON_SIZE + 2 * ICON_SLACK_X,
           ICON_SIZE + 2 * ICON_SLACK_Y]
    matched = recognize(icon.node, {"roi": roi})
    if matched is None:
        return None, f"「{label}」图标的检查没能完成，没有点"
    if not _hit(matched):
        return None, f"「{label}」的图标不在标签上方的原位（可能被别的东西盖住了），没有点"
    box = _box(matched)
    lit = _lit(recognize, ICON_LIT, box, icon.lit)
    if lit is None:
        return None, f"「{label}」图标亮度的检查没能完成，没有点"
    if not lit:
        return None, f"「{label}」的图标被压暗了，前面可能有认不出的弹窗，没有点"
    seen = _icon_text(recognize, box, icon.corners)
    if seen:
        return None, (f"「{label}」图标上文字的检查没能完成，没有点" if seen == "check"
                      else f"「{label}」的图标框里有不属于它的文字（可能被横幅或弹窗盖住了），没有点")
    seen = _label_text(recognize, label, window_x, box, icon.corners)
    if seen:
        return None, (f"「{label}」标签文字的检查没能完成，没有点" if seen == "check"
                      else f"「{label}」的标签框里有不属于它的文字（可能被横幅或弹窗盖住了），没有点")
    point, seen = _tap_region(recognize, icon, box, TAP_TINT)
    if seen:
        return None, f"「{label}」{TAP_REASONS[seen]}"
    return point, None


def duck_exposed(recognize, duck):
    """``(point, None)`` when the duck recognised at ``duck`` (its box) is exposed on this frame: its own template
    matches in its corner within CONFIRM_TOLERANCE of that box, at full brightness, with no other text in its box, and
    its tap region (whose centre is ``point``) matches its artwork; else ``(None, reason)``."""
    matched = recognize(DUCK_EXPOSED)
    if matched is None:
        return None, "鸭子图标的检查没能完成，没有点"
    if not _hit(matched) or not _near(_box(matched), duck):
        return None, "鸭子图标不完整或不在原位（可能被别的东西盖住了），没有点"
    lit = _lit(recognize, HUD_DUCK_LIT, duck)
    if lit is None:
        return None, "鸭子图标亮度的检查没能完成，没有点"
    if not lit:
        return None, "鸭子图标被压暗了，前面可能有认不出的弹窗，没有点"
    seen = _icon_text(recognize, duck, DUCK_CORNERS)
    if seen:
        return None, ("鸭子图标上文字的检查没能完成，没有点" if seen == "check"
                      else "鸭子图标的框里有不属于它的文字（可能被横幅或弹窗盖住了），没有点")
    point, seen = _tap_region(recognize, DUCK, _box(matched), HUD_DUCK_LIT)
    if seen:
        return None, f"鸭子{TAP_REASONS[seen]}"
    return point, None


def camera_exposed(recognize):
    """``(point, None)`` when the camera icon is exposed on this frame: its own template matches within
    CONFIRM_TOLERANCE of CAMERA_BOX, at full brightness (ICON_LIT over the matched box), with no text in its box, and
    its tap region (whose centre is ``point``) matches its artwork with its tint; else ``(None, reason)``. Only
    meaningful on a frame already recognised as the HUD."""
    matched = recognize(CAMERA.node)
    if matched is None:
        return None, "拍照图标的检查没能完成，没有点"
    if not _hit(matched) or not _near(_box(matched), CAMERA_BOX):
        return None, "拍照图标不完整或不在原位（可能被别的东西盖住了），没有点"
    box = _box(matched)
    lit = _lit(recognize, ICON_LIT, box, CAMERA.lit)
    if lit is None:
        return None, "拍照图标亮度的检查没能完成，没有点"
    if not lit:
        return None, "拍照图标被压暗了，前面可能有认不出的弹窗，没有点"
    seen = _icon_text(recognize, box, CAMERA.corners)
    if seen:
        return None, ("拍照图标上文字的检查没能完成，没有点" if seen == "check"
                      else "拍照图标的框里有不属于它的文字（可能被横幅或弹窗盖住了），没有点")
    point, seen = _tap_region(recognize, CAMERA, box, TAP_TINT)
    if seen:
        return None, f"拍照图标{TAP_REASONS[seen]}"
    return point, None


def locate_shortcut(recognize, label: str):
    """``(target, window_x)`` for the HUD shortcut whose label is ``label`` (the tap target and the centre of the
    window it was read in), or None when the label row does not show it consistently. Only meaningful on a frame
    already recognised as the HUD."""
    x0, y, width, height = LABEL_ROW
    centres, tops = [], []
    for x in range(x0, x0 + width - LABEL_WINDOW + 1, LABEL_STEP):
        result = recognize(HUD_LABEL, {"roi": [x, y, LABEL_WINDOW, height], "expected": label})
        if not _hit(result):
            continue
        text = _text(result)
        at = text.find(label)
        if at < 0:
            continue
        bx, by, bw, _bh = _box(result)
        centres.append(bx + bw * (at + len(label) / 2) / len(text))
        tops.append(by)
    if len(centres) < 2:
        return None
    centres.sort()
    median = centres[len(centres) // 2]
    if any(abs(c - median) > LABEL_AGREEMENT for c in centres):
        return None
    # The target is read again in a window about one label wide centred on the scan's estimate: it must read this
    # label there, so a point that drifted towards a neighbour (共鸣 sits next to 商城 and 奇迹之旅) is refused
    # instead of tapped, and the confirmation on the fresh frame measures the same way.
    window_x = round(median)
    target = _label_window(recognize, label, window_x)
    if target is None or abs(target[0] - median) > LABEL_AGREEMENT:
        return None
    return target, window_x


def _near(found, target, tolerance: int = CONFIRM_TOLERANCE) -> bool:
    """Whether two targets (points or boxes) would be tapped within CONFIRM_TOLERANCE of each other: boxes are
    compared at the point the dispatch taps, not at their corner."""
    if found is None or target is None:
        return False
    from android import touch_point
    a, b = touch_point(list(found)), touch_point(list(target))
    return all(abs(x - y) <= tolerance for x, y in zip(a, b))


def plan_tap(action: str, screen: Screen, recognize) -> Plan:
    """The tap for ``action`` on ``screen``. Raises ScreenUnrecognised when nothing may be tapped."""
    if action not in ACTIONS:
        raise ValueError(action)
    if screen.kind == DUPLICATE_LOGIN_KIND:  # never its ✕ or 确认, whatever was asked
        raise ScreenUnrecognised(DUPLICATE_LOGIN_STOP)
    if screen.kind == "quit_dialog":
        return Plan(screen.targets["cancel"], "cancel", action == "leave")
    if screen.kind == "unknown":
        raise ScreenUnrecognised(screen.reason)
    if action == "leave":
        if screen.kind == "hud":
            return Plan(None, "", True)  # already in the open world
        key = {"modal": "close", "page": "back"}[screen.kind]
        return Plan(screen.targets[key], key, True)
    if screen.kind != "hud":
        raise ScreenUnrecognised(f"「{ACTION_NAMES[action]}」只在大世界里能用，当前画面不是大世界")
    if action == "menu":  # the point on the duck's verified artwork, not the centre of its box
        point, reason = duck_exposed(recognize, screen.targets["duck"])
        if reason:
            raise ScreenUnrecognised(reason)
        return Plan(point, "duck", True)
    if action == "camera":  # the point on the camera's verified artwork at its fixed place
        point, reason = camera_exposed(recognize)
        if reason:
            raise ScreenUnrecognised(reason)
        return Plan(point, "camera", True)
    if action == "map":  # not covered by the exposed-control check (plan risk 158)
        return Plan(list(MINIMAP), "minimap", True)
    label = HUD_SHORTCUTS[action]
    found = locate_shortcut(recognize, label)
    if found is None:
        raise ScreenUnrecognised(f"大世界的快捷栏上找不到「{label}」")
    _target, window_x = found
    target, reason = shortcut_exposed(recognize, action, window_x)
    if reason:
        raise ScreenUnrecognised(reason)
    return Plan(target, "label", True, label, window_x)


def same_title(first: str, second: str) -> bool:
    """Two OCR'd page titles of the same page: equal but for whitespace (one live mail page read 「邮件 7/300 i」,
    「邮件7/300 i」 and 「邮件7/300i」 on consecutive frames)."""
    return re.sub(r"\s", "", first or "") == re.sub(r"\s", "", second or "")


def confirm_shortcut(plan: Plan, recognize):
    """``(target, None)``: the target of the shortcut ``plan`` (key "label", decided on a HUD frame by read_screen and
    plan_tap) seen again on a fresh frame, else ``(None, reason)``, a short reason naming the control, never the OCR'd
    text. ``recognize`` runs on the fresh frame. The confirming side has to reach the dispatch within
    CONFIRM_DEADLINE_S over the agent's IPC, so this frame is not classified again (read_screen); it runs only what
    the tap itself needs: read_screen's first vetoes (the 「重复登录提醒」 header, one ROI-limited OCR, then the 退出游戏
    title, its 取消 and a modal's close mark: any of them seen, or a check that could not run, refuses; a dialog does
    not always dim the HUD enough, and the dialog's ✕ need not match the close mark on every frame), the top-banner
    OCR (top_banner: 3.0's skip-tutorial banner puts its confirm button where 奇迹之旅 is) and shortcut_exposed in the
    deciding window (the label in that window, its own icon in place above it at full brightness, no other text in
    the icon or the label box, the tap region on the icon's artwork with its tint), its point within
    CONFIRM_TOLERANCE of the decided one. Not read again here: the duck, the back arrow, the duck's brightness, the
    modal's title and the HUD label row as a whole. A header seen refuses with exactly DUPLICATE_LOGIN_STOP as the
    reason, which pages.tap_shortcut turns into its DuplicateLogin stop with this frame."""
    action = next((name for name, label in HUD_SHORTCUTS.items() if label == plan.label), None)
    if plan.key != "label" or action is None:
        return None, "要点的快捷入口认不出，没有点"
    seen = duplicate_login(recognize)  # before any target can be returned (Codex p10-dup review round 1, finding 1)
    if seen is None:
        return None, "重复登录提醒的检查没能完成，没有点"
    if seen:
        return None, DUPLICATE_LOGIN_STOP
    for node, seen in ((QUIT_TITLE, "画面上有退出确认框"), (QUIT_CANCEL, "画面上像是有确认框"), (MODAL_CLOSE, "画面上有弹窗")):
        result = recognize(node)
        if result is None:
            return None, "确认框和弹窗的检查没能完成，没有点"
        if _hit(result):
            return None, f"{seen}，没有点「{plan.label}」"
    banner = top_banner(recognize)
    if banner:
        return None, banner
    # Read again in the same window as when deciding, so an unchanged strip reads the same; both coordinates are then
    # compared, and the shortcut must be exposed on this frame too.
    found, reason = shortcut_exposed(recognize, action, plan.window_x)
    if reason:
        return None, reason
    if not _near(found, plan.target):
        return None, f"「{plan.label}」快捷入口和刚才看到的不在同一个地方，没有点"
    return found, None


def confirm_tap(plan: Plan, screen: Screen, recognize):
    """The target of ``plan`` (decided on ``screen``) as seen again on a fresh frame, or None when that frame does
    not show the same screen with the same thing in the same place. ``recognize`` runs on the fresh frame. A shortcut
    (key "label") is confirmed by confirm_shortcut alone, without reading the screen again."""
    if plan.key == "label":
        return confirm_shortcut(plan, recognize)[0]
    fresh = read_screen(recognize)
    if fresh.kind != screen.kind or not same_title(fresh.title, screen.title):  # e.g. 设置 and 地图: one arrow place
        return None
    if plan.key == "minimap":
        return plan.target
    if plan.key == "duck":  # the point again on the fresh frame's duck, exposed there too
        if "duck" not in fresh.targets:
            return None
        point, _reason = duck_exposed(recognize, fresh.targets["duck"])
        return point if _near(point, plan.target, DUCK_STILL) else None
    if plan.key == "camera":  # exposed on the fresh frame too, its point not moved
        point, _reason = camera_exposed(recognize)
        return point if _near(point, plan.target, CAMERA_STILL) else None
    box = fresh.targets.get(plan.key)
    return box if _near(box, plan.target) else None
