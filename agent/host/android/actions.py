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
- anything else (an unrecognised screen, a known screen where the action means nothing) sends nothing.

The open-world HUD and a page each need text read by OCR as well as their icon (the shortcut labels; the page title
beside the arrow), so a failing OCR engine, which reports ordinary misses, cannot turn the quit confirmation (the
duck still shows behind it) into the HUD. Their icon must also be at full brightness: every dialog dims what is
behind it, so a dialog that is not recognised at all still keeps the HUD and pages from being recognised.

Game 3.0 added an undimmed banner across the top of the screen (upstream agent/daily/tutorial.py: 「检测到您在该引导停留
过长时间，是否跳过该引导？」 with a grey × and a pink ✓), where the HUD taps land (the shortcuts at y about 40, the duck).
Until the 3.0 phone layout is surveyed, a frame on which OCR reads that banner's wording anywhere in the top strip
(TOP_BANNER_ROI) is not the HUD, on the deciding and on the confirming frame alike, so nothing is tapped under it.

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
HUD_DUCK = "MaaNikki_Android_HudDuck"
HUD_DUCK_LIT = "MaaNikki_Android_HudDuckLit"
BACK_ARROW = "MaaNikki_Android_BackArrow"
BACK_ARROW_LIT = "MaaNikki_Android_BackArrowLit"
HUD_LABEL = "MaaNikki_Android_HudLabel"
PAGE_TITLE = "MaaNikki_Android_PageTitle"
NODES = (QUIT_TITLE, QUIT_CANCEL, MODAL_CLOSE, REDEEM_TITLE, HUD_DUCK, HUD_DUCK_LIT, BACK_ARROW, BACK_ARROW_LIT,
         HUD_LABEL, PAGE_TITLE)

# Observed on BlueStacks Air at 1280x720 (phase A survey): the big map opened from the minimap at (160,105).
MINIMAP = [130, 75, 60, 60]

HUD_SHORTCUTS = {"shop": "商城", "monthly": "奇迹之旅", "calendar": "奇想日历", "dress": "换装"}
ACTIONS = frozenset({"menu", "leave", "map", *HUD_SHORTCUTS})
ACTION_NAMES = {"menu": "打开美鸭梨菜单", "leave": "离开当前页面", "map": "地图", **HUD_SHORTCUTS}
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

# Safe-stop until the 3.0 re-survey: game 3.0's skip-tutorial banner sits in the top strip over the HUD (on PC its text
# is at [350,4,520,52] and its ✓ about 65 px right of the text). Its phone position is not surveyed, so the whole width
# of the strip every HUD tap lands in (the duck, the shortcut icons and their labels) is read; the HUD's own labels
# contain none of these words. Plain alternatives only (no character classes: the pattern is matched on UTF-8 text).
# Upstream's pink-✓ colour test is not used here: the phone HUD's own notification dots fall in that colour range in
# this strip on every saved 2.x HUD frame (about 1,000-1,500 such pixels), so it could not tell the banner apart.
TOP_BANNER_ROI = [0, 0, 1280, 100]
TOP_BANNER_TEXT = "引导|引導|跳过|跳過|路过|停留|是否"


class ScreenUnrecognised(Exception):
    """Nothing on the frame was positively recognised as a screen this action may tap on."""


@dataclass(frozen=True)
class Screen:
    kind: str  # "quit_dialog", "modal", "hud", "page" or "unknown"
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


def read_screen(recognize) -> Screen:
    """Classify one frame. ``recognize(node, override=None)`` runs a node on that same frame and returns a result
    with ``hit``, ``box`` and ``best_result`` (None when the recognition could not run: the screen is then
    unknown)."""
    title, cancel = recognize(QUIT_TITLE), recognize(QUIT_CANCEL)
    if title is None or cancel is None:
        return Screen("unknown", reason="退出确认框的检查没能完成")
    if _hit(title) and _hit(cancel):
        return Screen("quit_dialog", {"cancel": _box(cancel)})
    if _hit(title) or _hit(cancel):
        return Screen("unknown", reason="画面上像是有确认框，但不是认得的退出确认框")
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
            return Screen("unknown", reason="看到了大世界的鸭子图标，但读不出快捷栏的文字（文字识别可能不可用）")
        banner = recognize(HUD_LABEL, {"roi": list(TOP_BANNER_ROI), "expected": TOP_BANNER_TEXT})
        if banner is None:
            return Screen("unknown", reason="大世界顶部横幅的检查没能完成")
        if _hit(banner):
            return Screen("unknown", reason="大世界顶部有像「是否跳过该引导」的横幅，快捷入口的点可能落在横幅上，什么都没点")
        return Screen("hud", {"duck": _box(duck)})
    if _hit(arrow) and not _hit(duck):
        if not _hit(recognize(BACK_ARROW_LIT, {"roi": _box(arrow)})):
            return Screen("unknown", reason="返回箭头被压暗了，前面可能有认不出的弹窗")
        page_title = recognize(PAGE_TITLE)
        if not _hit(page_title) or _cjk(_text(page_title)) < 2:
            return Screen("unknown", reason="看到了返回箭头，但读不出页面标题（文字识别可能不可用）")
        return Screen("page", {"back": _box(arrow)}, title=_text(page_title))
    return Screen("unknown", reason="认不出当前画面（既不是大世界也不是带返回箭头的页面）")


def _label_window(recognize, label, x):
    """The tap target above ``label`` as read in a window about one label wide centred on ``x`` (the label's
    centre and the icon just above its text), or None when that window does not read it."""
    x0, y, _width, height = LABEL_ROW
    width = 18 * len(label) + 24
    result = recognize(HUD_LABEL, {"roi": [max(0, x - width // 2), y, width, height], "expected": label})
    text = _text(result)
    if not _hit(result) or label not in text:
        return None
    bx, by, bw, _bh = _box(result)
    centre = bx + bw * (text.find(label) + len(label) / 2) / len(text)
    return [round(centre), max(0, by - ICON_ABOVE_LABEL)]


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


def _near(found, target) -> bool:
    """Whether two targets (points or boxes) would be tapped within CONFIRM_TOLERANCE of each other: boxes are
    compared at the point the dispatch taps, not at their corner."""
    if found is None or target is None:
        return False
    from host.android import touch_point
    a, b = touch_point(list(found)), touch_point(list(target))
    return all(abs(x - y) <= CONFIRM_TOLERANCE for x, y in zip(a, b))


def plan_tap(action: str, screen: Screen, recognize) -> Plan:
    """The tap for ``action`` on ``screen``. Raises ScreenUnrecognised when nothing may be tapped."""
    if action not in ACTIONS:
        raise ValueError(action)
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
    if action == "menu":
        return Plan(screen.targets["duck"], "duck", True)
    if action == "map":
        return Plan(list(MINIMAP), "minimap", True)
    label = HUD_SHORTCUTS[action]
    found = locate_shortcut(recognize, label)
    if found is None:
        raise ScreenUnrecognised(f"大世界的快捷栏上找不到「{label}」")
    target, window_x = found
    return Plan(target, "label", True, label, window_x)


def same_title(first: str, second: str) -> bool:
    """Two OCR'd page titles of the same page: equal but for whitespace (one live mail page read 「邮件 7/300 i」,
    「邮件7/300 i」 and 「邮件7/300i」 on consecutive frames)."""
    return re.sub(r"\s", "", first or "") == re.sub(r"\s", "", second or "")


def confirm_tap(plan: Plan, screen: Screen, recognize):
    """The target of ``plan`` (decided on ``screen``) as seen again on a fresh frame, or None when that frame does
    not show the same screen with the same thing in the same place. ``recognize`` runs on the fresh frame."""
    fresh = read_screen(recognize)
    if fresh.kind != screen.kind or not same_title(fresh.title, screen.title):  # e.g. 设置 and 地图: one arrow place
        return None
    if plan.key == "minimap":
        return plan.target
    if plan.key == "label":
        # Read again in the same window as when deciding, so an unchanged strip reads the same; both coordinates
        # are then compared.
        found = _label_window(recognize, plan.label, plan.window_x)
        return found if _near(found, plan.target) else None
    box = fresh.targets.get(plan.key)
    return box if _near(box, plan.target) else None
