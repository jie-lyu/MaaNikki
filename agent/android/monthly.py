"""奇迹之旅奖励 (MaaNikki_MonthlyPass, "月卡") on the Android client: claim 旅行任务 and, when it shows an unmistakable
claim button, 旅行秘宝.

HUD -> 奇迹之旅 shortcut -> 旅行任务 tab -> 一键领取 if gold -> 旅行秘宝 tab -> 一键领取 if gold -> back to the HUD.
乐园构想 is not handled (locked on the surveyed account, never seen). The scope is fixed here: the PC task's options
(MonthlyPages) are not read, because an Android start submits empty options.

Every tap goes through the named actions or pages.tap_on_page (decided and confirmed on fresh focus-confirmed frames,
never next to 购买等级, 解锁悠远颂歌 or other forbidden words). What the saved frames show (1280x720): the page opens on
旅行秘宝; the left tabs 旅行秘宝 (label ~(69,212)) and 旅行任务 (~(68,330)) are gold when selected; 一键领取 at
~(790,654) is gold while 旅行任务 has something to claim (OCR drops 「一」 and reads 「键领取」); 旅行秘宝 with nothing to
claim shows no button there.

Device run 1 (2026-11-26): the 旅行任务 claim went straight back to the page with the button off; the 旅行秘宝 claim
(the task XP had levelled the pass up) brought up a 「恭喜获得」 reward layer: dimmed, title 「恭喜获得」 ~[570,165,136,42],
hint 「点击空白区域继续」 ~[569,640,140,19] at the bottom centre, no close mark. Taps on the hint did not close it; a tap
on blank space did. So a claim is a success only when fresh frames, a second apart, show the same tab again with the
button no longer gold. On the way there, the reward layer, recognised positively and over the 奇迹之旅 page, gets at
most one tap, at DISMISS_POINT (blank on the layer and on every saved 奇迹之旅 page), through pages.tap_on_layer. The
first other frame after a claim (another screen, a layer that is not over this page, a layer still there after that
one tap, a button face that is neither gold nor off) stops the task, sends nothing more and saves the frame. Tab and
claim taps are decided and confirmed only on frames that show the whole expected state of the page (read_view).
Opening the page or a tab waits through frames of the state being left, through an unrecognised frame or the page
between tabs only briefly, and stops on anything else (e.g. 商城) with that frame saved.

Device session 3b (game 3.0, 2026-12-01): the 旅行秘宝 claim brought up the same layer (title ~[568,160,140,49], hint
~[568,639,142,19], two item tiles, no buttons) and the run stopped on it: the 解锁悠远颂歌 corner template scored 0.898 on
the saved copy of the layer's first frame, 0.954 on a later one (the button now reads 查看悠远颂歌, and its face changed
between the two frames). The second landmark is now the page's 「奇迹之旅」 header text beside the level badge. A run
that starts on this layer (recognised positively, over the 奇迹之旅 page: what a stopped run leaves) closes it with the
same single guarded tap unless a dismissal was already sent on it (LAYER_TAP_FILE), requires the settled page, leaves
it by its back arrow and starts as from the HUD; any other start that is not the HUD is refused as before, its very
first frame included. On the HUD the account is told (account.identify) before the shortcut, so that a claim sent but
never seen to land is not sent again on a later run (PENDING_NAME). The 旅行任务 claim before it was seen to land (the button read off on the live frames; no
frame of that state is saved).

A frame of the expected state whose needed text OCR did not read (a scene particle beside it: the whole-preset client
run 5, 2026-12-07, read the redeem row's 使用 as 「使用.」) is not settled yet, never a wrong screen. The tab, claim and
dismissal taps are decided again on fresh frames within their own wait (pages.until_settled; both tap frames still need
the whole expected state), the waits read the page not settled until their deadline, the first look at a tab reads a
button not drawn yet again (and "nothing to claim" only from two frames SETTLE_SECONDS apart), and the layer with one of
its texts unread (partial_layer) is waited through, never tapped. Another page, a popup, another tab, a button face
that is neither gold nor off where a claim is checked, a guard refusal and the 「重复登录提醒」 stop at once.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import time

import cv2

from android import actions, claim_records, pages
from android.claim_records import RecordError

TITLE = "奇迹之旅"
TREASURE, TASK = "treasure", "task"
TAB_NODES = {TREASURE: "MaaNikki_Android_MonthlyTreasureTab", TASK: "MaaNikki_Android_MonthlyTaskTab"}
# Something only that tab's content shows: the 本周任务/本期任务 sub-tabs, the 旅途序曲 row label.
CONTENT_NODES = {TREASURE: "MaaNikki_Android_MonthlyTreasureContent", TASK: "MaaNikki_Android_MonthlyTaskContent"}
TAB_NAMES = {TREASURE: "旅行秘宝", TASK: "旅行任务"}
CLAIM_ALL = "MaaNikki_Android_MonthlyClaimAll"
LAYER_TITLE = "MaaNikki_Android_RewardLayerTitle"
LAYER_HINT = "MaaNikki_Android_RewardLayerHint"
# The 奇迹之旅 page as it shows blurred and dimmed under the reward layer, the same on either tab: the title corner (cut
# from device run 1's layer frames) and the 「奇迹之」 header text right of the level badge (cut from session 3b's game
# 3.0 layer frame, [315,78,108,38]; the progress bar below it and the layer's ring right of it left out). On the 11
# saved layer frames (2 of game 3.0, 9 of 2.11) they score >= 0.993 and >= 0.970; on the 81 other frames replayed
# (game 3.0 HUD, 奇迹之旅 page on both tabs, menu, calendar, mail, shop; 2.11 page and HUD) at most 0.802 and 0.658, and
# the header at most 0.658 by OpenCV over all 953 other saved frames. The 解锁悠远颂歌 corner used before scored 0.898 on
# 3.0's first layer frame (查看悠远颂歌 now; the button's face changed between the two layer frames).
LAYER_OVER_MONTHLY = ("MaaNikki_Android_RewardLayerOverMonthlyTitle", "MaaNikki_Android_RewardLayerOverMonthlyHeader")

# Tab labels in the 1280x720 frame: the selected tab's cell is gold behind the label (saved frames: 0.58-0.67 of the
# label box in range when selected, 0.000 when not; same HSV bounds and threshold as the PC monthly_tab_selected).
TAB_LABELS = {TREASURE: (25, 200, 88, 24), TASK: (25, 317, 86, 27)}
TAB_SELECTED = .45
# The 一键领取 button face. Gold (claimable, seen): gold 0.822. Off: no gold and a low-saturation face, as where there
# is no button (旅行秘宝 before and after its claim, seen: gold 0.000, grey 0.973) or a greyed button (not seen; the
# mail task's disabled bounds). Any other face (part gold, gold without its label, another colour) is unknown.
BUTTON_FACE = (670, 640, 210, 40)
ENABLED_GOLD, NONE_GOLD, NONE_GREY = .4, .05, .8
# After a claim: the settled state must hold this long, on at least two fresh frames, before it counts.
SETTLE_SECONDS = 1.0
CLAIM_WAIT = 10
# Opening the page or a tab: frames of the state being left are waited through (up to OPEN_WAIT); an unrecognised
# frame or the page between tabs only within TRANSITION_ALLOWANCE of the tap; anything else stops at once.
OPEN_WAIT = 5
TRANSITION_ALLOWANCE = 1.5
# The reward layer's dismissal tap: a point blank on the layer and on the 奇迹之旅 page beneath it (both tabs), at least
# 40 px from every label, button, item tile, image edge and screen border (DISMISS_CLEARANCE). Run 1 closed the layer at
# (640,700) and the fit before used (600,705): both lie within 40 px of the bottom border (review p6-monthly-r1, 3).
# This point lies in the band between the 「N天N小时」 timer and the layer's hint, below the content panel. Measured by
# replay (full-frame OCR rows, the forbidden-word check, Canny edges) on 30 frames: game 3.0 layer x2 (session 3b), 3.0
# page x10 (session 2: 旅行秘宝 without a button x7, 旅行任务 lit x3), 2.11 layer x9, 2.11 page x9 (both tabs, 旅行任务
# lit; 旅行秘宝 after its claim). No forbidden word near it on any; nearest text 68 px (a 旅行任务 row's 「800」/「1800」
# above), on the layers 86 px (the hint, right of it); the 「35天11小时」 timer 76 px, the 一键领取 graphic ~177 px; the
# nearest image edge 54 px (the content panel's lower border; drifting dust motes of 2-5 px aside, seen 23 px away on
# some frames); 59 px from the bottom border, the others farther. 一键领取 greyed out is not saved on 3.0.
DISMISS_POINT = (480, 660)
DISMISS_CLEARANCE = 40
AFTER_DISMISS_WAIT = 5

# What survives a stop (review p6-monthly-r1, 1), so that a restart never sends the same dismissal or claim again:
# - LAYER_TAP_FILE, one per data folder (the device's screen, not an account): written right before a dismissal tap on
#   the reward layer, removed when a run sees the 奇迹之旅 page or the HUD without the layer. A start that finds the
#   layer up with it present refuses (the layer was tapped once already and did not go).
# - PENDING_NAME, per game account (android.account.record_path, the account told from the HUD at the start):
#   the tabs whose claim was sent and whose button has not yet been seen off. Written right before the claim tap,
#   cleared when that tab's button is seen off. A tab found gold while pending stops without a claim.
# A record that cannot be read or written refuses the tap it guards (RecordError: the task stops, nothing more sent).
# A record written for a tap that then did not complete is taken back only when DeviceInputState.inputs did not
# move across the tap call (take_back_if_unsent); otherwise, or when the count cannot be read, it stays.
LAYER_TAP_FILE = ("config", "android", "monthly_layer_tap.json")
PENDING_NAME = "monthly_pending.json"
# Fixed texts (no OCR, no account key): which record, and that deleting it resets it.
MARKER_BROKEN = ("奇迹之旅的安卓记录（数据目录里的 config/android/monthly_layer_tap.json）读不出或写不进去；"
                 "确认游戏里没有停在「恭喜获得」奖励层上之后，删掉这个文件就会重置")
PENDING_BROKEN = ("奇迹之旅的安卓领取记录（数据目录里的 config/android/accounts/<账号>/monthly_pending.json）读不出或写不进去；"
                  "确认游戏里两个页签的奖励都处理过之后，删掉这个文件就会重置")


def data_root():
    from android.paths import DATA_ROOT
    return DATA_ROOT


_now = claim_records.now_text


class LayerTapMarker:
    """The dismissal tap sent on the reward layer and not yet seen to have closed it (LAYER_TAP_FILE in ``root``)."""

    def __init__(self, root):
        self.path = Path(root).joinpath(*LAYER_TAP_FILE)

    def is_set(self) -> bool:
        try:
            if not self.path.exists():
                return False
            data = json.loads(self.path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as error:
            raise RecordError(MARKER_BROKEN) from error
        if not isinstance(data, dict) or not isinstance(data.get("tapped_at"), str):
            raise RecordError(MARKER_BROKEN)
        return True

    def set(self):
        from file_io import write_json
        try:
            write_json(self.path, {"schema_version": 1, "scope": "android_device_screen", "layer": "monthly_reward",
                                   "tapped_at": _now()})
        except (OSError, ValueError) as error:
            raise RecordError(MARKER_BROKEN) from error

    def clear(self):
        try:
            if self.path.exists():
                self.path.unlink()
        except OSError as error:
            raise RecordError(MARKER_BROKEN) from error


class PendingClaims(claim_records.PendingRecord):
    """The tabs of one game account (``binding``: android.account.Binding) whose claim was sent and whose button
    has not been seen off since (PENDING_NAME; claim_records.PendingRecord). ``binding`` must still be valid (no
    focus change since it was told) when a claim is recorded."""

    def __init__(self, root, binding):
        super().__init__(root, binding, PENDING_NAME, TAB_NAMES, PENDING_BROKEN)

    def tabs(self) -> set:
        return self.keys()


def _fraction(frame, box, lower, upper) -> float:
    x, y, w, h = box
    hsv = cv2.cvtColor(frame[y:y + h, x:x + w], cv2.COLOR_BGR2HSV)
    return cv2.countNonZero(cv2.inRange(hsv, lower, upper)) / (w * h)


def tab_gold(frame, tab) -> float:
    return _fraction(frame, TAB_LABELS[tab], (10, 40, 100), (35, 200, 255))


def button_gold(frame) -> float:
    return _fraction(frame, BUTTON_FACE, (10, 85, 130), (35, 255, 255))


def button_grey(frame) -> float:
    return _fraction(frame, BUTTON_FACE, (0, 0, 85), (180, 65, 235))


@dataclass(frozen=True)
class View:
    """One fresh frame of the 奇迹之旅 page: which tab is selected and what the 一键领取 button shows ("enabled": the
    label and a gold face; "none": no gold and a low-saturation face, the button gone or greyed; "unknown": any other
    face)."""
    tab: str
    button: str
    gold: float


def read_view(frame, recognize) -> View | None:
    """The page's state on one frame already recognised as the 奇迹之旅 page, or None when it is not settled on
    exactly one tab with that tab's content showing (a layer over it, a tab switch in progress, an unseen layout)."""
    selected = [tab for tab, node in TAB_NODES.items()
                if actions._hit(recognize(node)) and tab_gold(frame, tab) >= TAB_SELECTED]
    if len(selected) != 1 or not actions._hit(recognize(CONTENT_NODES[selected[0]])):
        return None
    gold, label = button_gold(frame), actions._hit(recognize(CLAIM_ALL))
    if label and gold >= ENABLED_GOLD:
        button = "enabled"
    elif gold <= NONE_GOLD and button_grey(frame) >= NONE_GREY:
        button = "none"
    else:
        button = "unknown"
    return View(selected[0], button, round(gold, 3))


def is_reward_layer(screen, recognize) -> bool:
    """The 「恭喜获得」 reward layer over the 奇迹之旅 page, positively: no page, HUD, modal or quit dialog was
    recognised, the quit and modal checks ran and found nothing, the layer's title and its bottom-centre hint are read,
    and the 奇迹之旅 page is recognised beneath the dim (title corner and 解锁悠远颂歌 corner)."""
    if screen is None or screen.kind != "unknown":
        return False
    for node in (actions.QUIT_TITLE, actions.QUIT_CANCEL, actions.MODAL_CLOSE):
        result = recognize(node)
        if result is None or actions._hit(result):
            return False
    return all(actions._hit(recognize(node)) for node in (LAYER_TITLE, LAYER_HINT, *LAYER_OVER_MONTHLY))


def layer_text(recognize) -> bool:
    """The reward layer's title or hint is read (or the check did not run): a 「恭喜获得」 layer, over whatever page, is
    something positively recognised, never a frame in transition (review p6-monthly-r1)."""
    for node in (LAYER_TITLE, LAYER_HINT):
        result = recognize(node)
        if result is None or actions._hit(result):
            return True
    return False


def partial_layer(screen, recognize) -> bool:
    """The reward layer over the 奇迹之旅 page with only one of its two texts read on this frame (OCR flicker): no page,
    HUD, modal or quit dialog recognised (those checks ran), both of the page's landmarks beneath the dim
    (LAYER_OVER_MONTHLY) found, exactly one of LAYER_TITLE and LAYER_HINT read. Not settled yet: waited through, never
    tapped on (is_reward_layer needs both texts)."""
    if screen is None or screen.kind != "unknown":
        return False
    for node in (actions.QUIT_TITLE, actions.QUIT_CANCEL, actions.MODAL_CLOSE):
        result = recognize(node)
        if result is None or actions._hit(result):
            return False
    if not all(actions._hit(recognize(node)) for node in LAYER_OVER_MONTHLY):
        return False
    return actions._hit(recognize(LAYER_TITLE)) != actions._hit(recognize(LAYER_HINT))


def classify(rt, screen, frame, recognize):
    """``(kind, view)`` for one frame: "view" (the settled 奇迹之旅 page, ``view`` set), "unsettled" (the 奇迹之旅 page
    not settled on one tab with its content), "layer" (the reward layer over that page), "invalid" (voided by a focus
    change: it shows nothing) or "other" (anything else)."""
    if not rt._frame_still_valid(frame):
        return "invalid", None
    if pages.is_page(screen, TITLE):
        view = read_view(frame, recognize)
        return ("view", view) if view is not None else ("unsettled", None)
    return ("layer" if is_reward_layer(screen, recognize) else "other"), None


def look(rt):
    """``(kind, view, frame, screen, recognize)`` from one fresh frame (classify); kind None when the run stopped."""
    screen, frame, recognize = pages.screen_now(rt)
    if frame is None:
        return None, None, None, None, None
    kind, view = classify(rt, screen, frame, recognize)
    return kind, view, frame, screen, recognize


def expected(tab, button=None):
    """``accept(frame, recognize)`` for pages.tap_on_page: the frame is the settled 奇迹之旅 page on ``tab`` (its
    content showing, the only tab selected) and, when given, with the button in state ``button``."""
    def accept(frame, recognize):
        view = read_view(frame, recognize)
        return view is not None and view.tab == tab and (button is None or view.button == button)
    return accept


class Stop(Exception):
    """Something unexpected: report it and send nothing more (not even the way back). ``frames`` are saved."""

    def __init__(self, reason, frames=()):
        super().__init__(reason)
        self.frames = [frame for frame in frames if frame is not None]


def wait_state(rt, what, done, source):
    """Poll fresh frames until ``done(kind, view)`` holds and return that view. Frames for which ``source(screen,
    kind, view)`` holds (the state being left) are waited through up to OPEN_WAIT, and so are frames of the 奇迹之旅
    page not settled on one tab ("unsettled": between tabs, or a tab label or its content marker not read on that
    frame, e.g. OCR flicker beside a scene particle: client run 5, 2026-12-07); a frame on which nothing is recognised
    yet (pages.nothing_recognised) only within TRANSITION_ALLOWANCE; any other frame (another page, the quit title, an
    unknown popup's close mark, a reward layer's text, ...), or the time running out, saves that frame and stops. None
    when the run stopped."""
    start = time.monotonic()
    while not rt.stopped:
        kind, view, frame, screen, recognize = look(rt)
        if kind is None:
            return None
        if kind != "invalid":
            if done(kind, view):
                return view
            elapsed = time.monotonic() - start
            transition = kind == "other" and pages.nothing_recognised(screen, recognize) and not layer_text(recognize)
            if not (source(screen, kind, view) or kind == "unsettled"
                    or (transition and elapsed <= TRANSITION_ALLOWANCE)):
                raise Stop(f"{what}时出现了不该出现的画面", [frame])
            if elapsed >= OPEN_WAIT:
                raise Stop(f"{what}超时", [frame])
        rt.pause(.4)
    return None


def open_tab(rt, tab) -> bool:
    """Select ``tab``: only from a recognised view of the page; a guarded tap on its label (both tap frames must be
    the settled page on the other tab) unless it is already selected, then wait for it to settle."""
    view = wait_state(rt, f"切换到「{TAB_NAMES[tab]}」之前确认页面", lambda kind, v: kind == "view",
                      lambda screen, kind, v: False)
    if view is None or rt.stopped:
        return False
    if view.tab == tab:
        return True
    source = view.tab
    # The page still on the source tab (or not settled on one) with the label or the view not read on a tap frame is
    # not settled yet: decided again within OPEN_WAIT. The other tab already selected, or another screen, stops.
    if not pages.until_settled(rt, lambda: pages.tap_on_page(rt, TITLE, TAB_NODES[tab], accept=expected(source),
                                                             retry=False),
                               lambda s, f, r: pages.is_page(s, TITLE)
                               and ((v := read_view(f, r)) is None or v.tab == source), OPEN_WAIT):
        return False
    view = wait_state(rt, f"切换到「{TAB_NAMES[tab]}」", lambda kind, v: kind == "view" and v.tab == tab,
                      lambda screen, kind, v: kind == "view" and v.tab == source)
    return view is not None and not rt.stopped


def sent_inputs():
    """claim_records.sent_inputs (here, so that the tests can count this task's inputs)."""
    return claim_records.sent_inputs()


def take_back_if_unsent(before, clear):
    """claim_records.take_back_if_unsent against sent_inputs now."""
    claim_records.take_back_if_unsent(before, sent_inputs(), clear)


def dismiss_layer(rt, tab=None) -> bool:
    """One guarded tap on blank space of the reward layer (pages.tap_on_layer: the layer over the 奇迹之旅 page on
    both tap frames). When a tap frame is not that layer, that frame decides: a positively recognised return to the
    expected tab (any tab when ``tab`` is None: the layer found at the start) continues (nothing was sent); anything
    else saves it and stops. No second attempt. LAYER_TAP_FILE is written before the tap (RecordError when it cannot
    be: no tap) and taken back only when the input count proves nothing was sent (take_back_if_unsent)."""
    marker = LayerTapMarker(data_root())
    marker.set()  # before the tap: a record that cannot be written sends nothing (RecordError)
    before = sent_inputs()
    try:
        # A tap frame of the layer over the page with one of its texts not read yet is decided again within
        # AFTER_DISMISS_WAIT (partial_layer); any other refusing frame decides below at once.
        sent = pages.until_settled(rt, lambda: pages.tap_on_layer(rt, "奇迹之旅页面上的「恭喜获得」奖励层", is_reward_layer,
                                                                  DISMISS_POINT),
                                   lambda s, f, r: partial_layer(s, r), AFTER_DISMISS_WAIT)
    except pages.LayerMismatch as mismatch:
        take_back_if_unsent(before, marker.clear)
        if rt.stopped:
            return False
        kind, view = classify(rt, mismatch.screen, mismatch.frame, mismatch.recognize)
        if kind == "view" and (tab is None or view.tab == tab) and view.button != "unknown":
            return True
        where = "奇迹之旅页面" if tab is None else f"「{TAB_NAMES[tab]}」页签"
        raise Stop(f"「恭喜获得」奖励层在点之前变了，但画面没有回到{where}", [mismatch.frame])
    except BaseException:  # a guard refusal, a stop, a device error: kept unless provably nothing went down
        take_back_if_unsent(before, marker.clear)
        raise
    if not sent:  # the run stopped: before or after the send
        take_back_if_unsent(before, marker.clear)
    return sent


def bound(rt, pending, name, frame=None):
    """Stop (any pending claim kept) unless the account told at the start still holds: no focus change since."""
    if not pending.binding.valid(rt):
        raise Stop(f"开始时认出游戏账号之后焦点变过，没法确认还是同一个账号，「{name}」没有领取，记录也没有改",
                   [frame] if frame is not None else [])


def claim(rt, tab, pending) -> bool:
    """Claim on the selected ``tab`` when 一键领取 is gold and no claim of it is pending in ``pending`` (PendingClaims:
    recorded before the tap, cleared once the button is seen off). True when there was nothing to claim or the claim
    was seen to land (the same tab, settled, button off).

    The first look (first_look) reads the page again within OPEN_WAIT while it is not settled or the button's face is
    unknown on this tab, and takes "nothing to claim" only from two frames SETTLE_SECONDS apart."""
    name = TAB_NAMES[tab]
    looked = first_look(rt, tab)
    if looked is None:
        return False
    kind, view, frame, settled = looked
    if kind != "view" or view.tab != tab:
        raise Stop(f"「{name}」页签没有停稳，认不出页面", [frame])
    if view.button == "none" and settled:
        bound(rt, pending, name, frame)  # seen off for the account told at the start, else kept
        pending.clear(tab)
        rt.log(f"{name}没有可领取的奖励。")
        return True
    if view.button == "none":
        raise Stop(f"「{name}」页签的「一键领取」按钮一直没有停稳（没能在相隔 {SETTLE_SECONDS:g} 秒的两张截图上"
                   "都读到没有可领取的奖励）", [frame])
    if view.button != "enabled":
        raise Stop(f"「{name}」页签的「一键领取」按钮状态认不出（金色占比 {view.gold}）", [frame])
    if tab in pending.tabs():
        raise Stop(f"之前领取过「{name}」，但没有看到「一键领取」熄灭，现在它仍是金色；为免重复领取，没有再点。"
                   f"如果其实没有领到，请手动领取一次，之后会自动恢复", [frame])
    bound(rt, pending, name, frame)
    pending.mark(tab)  # before the tap: a record that cannot be written sends nothing (RecordError)
    # Both tap frames must show the whole expected state (this tab, settled, the button labelled and gold) and the
    # account told at the start must still hold (no focus change since).
    gold = expected(tab, "enabled")
    before = sent_inputs()
    try:
        # A tap frame of the page with the face still gold, on this tab or not settled on one, whose label or view is
        # not read (OCR flicker) is decided again within OPEN_WAIT; a face that is not gold (off: claimed elsewhere),
        # the other tab, another screen or a void account binding stops at once.
        sent = pages.until_settled(
            rt, lambda: pages.tap_on_page(rt, TITLE, CLAIM_ALL, retry=False, accept=lambda frame_, recognize_:
                                          pending.binding.valid(rt) and gold(frame_, recognize_)),
            lambda s, f, r: pages.is_page(s, TITLE) and pending.binding.valid(rt) and button_gold(f) >= ENABLED_GOLD
            and ((v := read_view(f, r)) is None or v.tab == tab), OPEN_WAIT)
    except BaseException:  # a mismatch, a guard refusal, a stop, a device error: kept unless provably unsent
        take_back_if_unsent(before, lambda: pending.clear(tab))
        raise
    if not sent:  # the run stopped: before or after the send
        take_back_if_unsent(before, lambda: pending.clear(tab))
        return False
    # Every frame after the tap must be this tab's view with the button still gold (the claim has not shown yet) or
    # off (success once that holds on fresh frames at least SETTLE_SECONDS apart with nothing else between), or the
    # reward layer over the page (one dismissal tap, no more). Frames not settled yet are waited through until the
    # deadline, without any tap, and start the settling over: the page not settled on a tab, a frame on which nothing
    # is recognised (no layer text either), the layer with one of its texts unread (partial_layer). The first frame
    # that is none of these stops the task there, with nothing more sent; so does a button face that is neither gold
    # nor off on this tab (the documented contract: an unseen face is never success).
    deadline, settled_at, settled_frames, dismissed, kind = time.monotonic() + CLAIM_WAIT, None, 0, False, None
    while not rt.stopped and time.monotonic() < deadline:
        kind, view, frame, screen, recognize = look(rt)
        if kind is None:
            return False
        if kind == "view" and view.tab == tab and view.button == "none":
            settled_at = time.monotonic() if settled_at is None else settled_at
            settled_frames += 1
            if settled_frames >= 2 and time.monotonic() - settled_at >= SETTLE_SECONDS:
                bound(rt, pending, name, frame)
                pending.clear(tab)
                if dismissed:
                    LayerTapMarker(data_root()).clear()  # the page without the layer
                rt.log(f"{name}奖励已领取。")
                return True
        elif kind == "view" and view.tab == tab and view.button == "enabled":
            settled_at, settled_frames = None, 0
        elif kind == "layer":
            settled_at, settled_frames = None, 0
            if not dismissed:
                dismissed = True
                if not dismiss_layer(rt, tab):
                    return False
                deadline = max(deadline, time.monotonic() + AFTER_DISMISS_WAIT)
                continue
        elif kind == "unsettled" or (kind == "other" and (
                (pages.nothing_recognised(screen, recognize) and not layer_text(recognize))
                or partial_layer(screen, recognize))):
            settled_at, settled_frames = None, 0  # not settled yet: waited for until the deadline
        elif kind != "invalid":  # a frame voided by a focus change shows nothing either way
            what = (f"按钮状态认不出（金色占比 {view.gold}）" if kind == "view" and view.tab == tab
                    else "认不出的画面（不是这个页签，也不是奇迹之旅上的奖励层）")
            raise Stop(f"领取「{name}」之后出现了{what}", [frame])
        rt.pause(.4)
    if rt.stopped:
        return False
    if kind == "layer" and dismissed:
        raise Stop(f"领取「{name}」后的「恭喜获得」奖励层点了一次空白处仍然没有关闭", [frame])
    raise Stop(f"领取「{name}」之后没有回到「一键领取」已熄灭的页签", [frame])


def first_look(rt, tab):
    """``(kind, view, frame, settled)`` of the first look at ``tab`` before its claim: fresh frames are read again within
    OPEN_WAIT while the page is not settled on a tab ("unsettled") or shows ``tab`` with a button face that is unknown
    (not drawn yet, or its label not read beside a gold face), and while it shows ``tab`` with the button off until that
    is read on two frames at least SETTLE_SECONDS apart (``settled`` True; from the end of the first one's reading to
    the request of the later one): a page whose button is not drawn yet must not read as nothing to claim. Any other
    frame (the button gold, another tab, another screen) ends the look at once, as does the time running out (the last
    frame, ``settled`` False). None when the run stopped."""
    start, none_since = time.monotonic(), None
    while True:
        requested = time.monotonic()
        kind, view, frame, _screen, _recognize = look(rt)
        if kind is None:
            return None
        on_tab = kind == "view" and view.tab == tab
        if on_tab and view.button == "none":
            if none_since is None:
                none_since = time.monotonic()  # the end of this frame's reading
            elif requested - none_since >= SETTLE_SECONDS:
                return kind, view, frame, True
        elif kind == "unsettled" or (on_tab and view.button == "unknown"):
            none_since = None  # not settled: the off face must be read again on two frames
        elif kind != "invalid":
            return kind, view, frame, False
        if time.monotonic() - start >= OPEN_WAIT:
            return kind, view, frame, False
        if not rt.pause(.4):
            return None


def open_page(rt):
    """To the settled 奇迹之旅 page from the HUD, the account told on the way: its PendingClaims, or None when the run
    stopped or the start was refused; Stop on anything unexpected.

    A start frame that is the reward layer over this page (what a run stopped on it leaves) gets dismiss_layer's one
    guarded tap, unless LAYER_TAP_FILE says a dismissal was already sent (then: stop, that frame saved). After the tap
    the page must show settled (layer frames waited through up to OPEN_WAIT: the layer still up then stops, with no
    second tap) and is left by its back arrow like any page at the start. Any other start: to_hud judges the start
    frame itself first (a screen it would not leave is saved and refused). On the HUD the account is told
    (account.identify, nothing sent; one that cannot be told stops before any input) and its record read, then the
    strict shortcut tap and the page."""
    from android import account
    start = time.monotonic()
    while True:  # the layer with one of its texts not read yet is read again within OPEN_WAIT (partial_layer)
        kind, _view, frame, screen, recognize = look(rt)
        if kind is None:
            return None
        if not (kind == "other" and partial_layer(screen, recognize) and time.monotonic() - start < OPEN_WAIT):
            break
        if not rt.pause(.4):
            return None
    marker, first = LayerTapMarker(data_root()), (screen, frame, recognize)
    if kind == "layer":
        if marker.is_set():
            raise Stop("开始时停在奇迹之旅的「恭喜获得」奖励层上，但之前已经点过一次空白处、它没有关闭，没有再点；"
                       "请手动关闭它", [frame])
        rt.log("开始时停在奇迹之旅的「恭喜获得」奖励层上，先点一次空白处关闭它。")
        if not dismiss_layer(rt):
            return None
        if wait_state(rt, "关闭奖励层后回到奇迹之旅页面", lambda kind, v: kind == "view",
                      lambda screen, kind, v: kind == "layer") is None or rt.stopped:
            return None
        marker.clear()  # the page without the layer
        first = None  # the page is left from fresh frames
    elif kind in ("view", "unsettled"):
        marker.clear()
    start = []
    # The start frame itself is to_hud's first look: a quit dialog, a banner or another screen seen only on it still
    # refuses the start, with that frame.
    # After the start dismissal (first None) only the 奇迹之旅 page's own back arrow may be tapped on the way.
    only_monthly = None if first is not None else (lambda title, frame_, recognize_: pages.same_title(title, TITLE))
    if not pages.to_hud(rt, rejected=lambda frame, reason: start.append((frame, reason)), single=True, first=first,
                        accept=only_monthly):
        for frame, reason in start:  # the screen the task would not start from (e.g. a layer over another page)
            rt.diagnostic("android_monthly_start", f"开始时不在大世界，也没法安全地回去：{reason}", image=frame)
        fail(rt, "没能回到大世界")
        return None
    marker.clear()  # the HUD
    try:
        binding = account.identify(rt)
    except account.Unidentified as error:
        raise Stop(f"{account.refusal(error)}，不知道是哪个账号的领取记录，没有开始", error.frames) from None
    if binding is None or rt.stopped:
        return None
    pending = PendingClaims(data_root(), binding)
    pending.load()  # unreadable: stop before any input
    # The strict shortcut tap (as the weekly gifts), not the named action: that one cancels a quit dialog and goes on
    # (decision 2); here any screen but the HUD on either tap frame stops with that frame.
    if not pages.tap_shortcut(rt, "monthly"):
        return None
    # From the HUD to the settled page: HUD frames are waited through, anything else stops.
    if wait_state(rt, "打开奇迹之旅页面", lambda kind, v: kind == "view",
                  lambda screen, kind, v: screen.kind == "hud") is None:
        return None
    return pending


def run(rt) -> bool:
    from navigation.models import NavigationError
    claimed = None
    try:
        pending = open_page(rt)
        if pending is None:
            return False
        claimed = (open_tab(rt, TASK) and claim(rt, TASK, pending)
                   and open_tab(rt, TREASURE) and claim(rt, TREASURE, pending))
    except Stop as error:
        for index, frame in enumerate(error.frames):
            rt.diagnostic(f"android_monthly_stop_{index}", str(error), image=frame)
        fail(rt, str(error))
    except pages.FrameMismatch as error:  # a tab or claim tap frame that was not the expected page: no retry
        rt.diagnostic("android_monthly_stop_0", str(error), image=error.frame)
        fail(rt, str(error))
    except (pages.GuardRefusal, actions.ScreenUnrecognised, NavigationError) as error:
        if getattr(error, "frame", None) is not None:  # the refusing frame (a guard refusal's row only saved here)
            rt.diagnostic("android_monthly_stop_0", pages.diagnostic_reason(error), image=error.frame)
        fail(rt, str(error))
    except RecordError as error:  # the tap it guards was not sent
        fail(rt, str(error))
    # The way back only after a successful result: after a stop, a guard refusal or a fatal error (raised past this
    # point, e.g. the device stopped answering) nothing more is sent.
    if not claimed:
        return False
    try:
        if rt.stopped or not pages.back_through(rt, (TITLE,)):
            return fail(rt, "没能回到大世界")
    except (actions.ScreenUnrecognised, NavigationError) as error:  # a back-arrow frame that refused, or a guard
        if getattr(error, "frame", None) is not None:
            rt.diagnostic("android_monthly_stop_0", pages.diagnostic_reason(error), image=error.frame)
        return fail(rt, str(error) if isinstance(error, pages.GuardRefusal) else "没能回到大世界")
    return True


def fail(rt, reason) -> bool:
    from android.device import android_user_stop
    if not rt.stopped and not android_user_stop():  # a user stop is no failure
        rt.log(f"奇迹之旅奖励：{reason}，本项未完成。")
    return False
