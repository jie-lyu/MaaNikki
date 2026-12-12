"""The 每日灵感 wishes read and a plan reported (朝夕心愿 and 星海拾光; page track lead 60, 2026-12-10).

Before anything is done for a wish, every wish bottle (朝夕心愿) or card (星海拾光) whose value label can be read is
selected by one tap on that label and its description read in the panel below (daily.WISH_DETAIL); each is classified
with upstream's rules (wish_rules) and matched to what Android can do for it. The plan is the task's report (what the
wishes are, what this run's switches do, which switch would add what, what Android cannot do yet); the one decision
it feeds is whether this task's photo (C) and like (D) switches, when on, act on this run (wanted).

Device survey (lead 59, 2026-12-10 10:55-10:58, both tabs): a tap on an unfinished wish's value label (a star, then
「100」/「200」/「300」) only selects it (it glows, a small arrow above) and the panel shows its description; nothing
opens, nothing needs closing. Finished wishes show a tick and no label: never tapped, reported as done. The selected
wish's label glows and reads badly (「2」/「20」 for 「200」); its description is the one the panel shows before any tap.
The labels float a little (朝夕心愿's bottles swing on strings). Read over the whole wish row the OCR misses the small
星海拾光 「100」 (0 of 8 saved frames); read in a small box around its place it reads 8 of 8 (lead 60, offline on lead
59's frames): each tab's label places seen (SLOTS) are read in their own small box, the whole row once more for a label
elsewhere. 朝夕心愿's right-hand shell hangs its label beside the score column: with the score at 200 the two read as one
row (「20200」): SCORE_BAND keeps any label read beside the score out, and the shell's label is read alone in its own
box above the score's digits (SHELL, page lead 65: 15 of 15 saved frames of 12-10 at the score 200).

The tap: decided and confirmed on two fresh frames (pages.tap_on_page, exact title 每日灵感) that each show exactly the
settled view the scan started from (tab, score, circles), the account binding valid, the same DAILY_WORDS buttons, the
label read exactly once in its box at a label's size, outside the score band and the circle column, no DAILY_WORDS
word (立即前往, 星光小铺, ...) near it. Never a circle, never a button, never a finished wish.

What cannot be read is never a stop (orchestrator 12-10, rule 1): a label not read on its tap frames gets no tap and
is reported 「没读到」; the page found changed while no selection tap waits to be judged (before the reading, between
taps, on a refused tap's frames) ends the reading with what was read, and the task goes on as before this unit (the
switches, then the claims, which check their own frames). Only after a sent tap must the page stay a plain selection:
two frames SETTLE_SECONDS apart showing the same view and buttons within SELECT_WAIT; another screen, a layer, another
tab, a changed score or circle, or no two such frames is the designed stop (WishStop), after which daily.run leaves by
the page's own guarded back arrows (rule 2).
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
import re
import time

from android import actions, daily, pages

LABEL = daily.WISH_LABEL  # android_daily.json: OCR, ^[123]00$ (the roi is always overridden)
VALUES = (100, 200, 300)
LABEL_TEXT = re.compile(r"[123]00")
# A label's OCR box: lead 59's frames 27-80 x 16-42 (朝夕心愿's at the top of that); the device run of 12-10 11:23 refused
# 朝夕心愿 labels on their tap frames (the bounds were 80 x 42 then). A box the size of the box read in is no label.
LABEL_W, LABEL_H = (18, 110), (12, 60)
# Each tab's label places seen on 2026-12-10 (lead 59's frames), each read in its own box (x, y, w, h):
# 朝夕心愿: the left shell's 「200」 [370-383, 457, 62-70, 32], the bottle's 「100」 [569-578, 340-345, 63-77, 33-41], the
# frame's 「200」 [768-779, 384-387, 65-77, 35-41], the right shell's 「200」 at about [1040-1090, 330-360] (beside the
# score column). 星海拾光: the cards' 「200」 [437, 357-365, 50-54] (selected: glowing), 「300」 [616-618, 396-404, 38-40, 23-28],
# 「100」 [868-874, 385-405, 37-53, 22-49], 「200」 [1020-1036, 370-395, 27-51, 17-55].
SLOTS = {
    daily.ZHAOXI: ((345, 440, 135, 70), (545, 325, 135, 75), (745, 368, 130, 75), (1010, 318, 100, 60)),
    daily.XINGHAI: ((415, 375, 100, 65), (590, 385, 95, 60), (848, 383, 92, 55), (1005, 372, 100, 60)),
}
ROW = (280, 300, 880, 260)  # x 280-1160, y 300-560: the floating wishes, above the panel, left of the circles
COLUMN_LEFT = 1150  # the circles begin at x 1172: no label box reaches past this
SCORE_BAND = 26  # no label box within this many px (vertically) of the pointer's row, right of SCORE_BAND_LEFT
SCORE_BAND_LEFT = 1030
SAME_PLACE = 30  # two label boxes whose centres lie this close are the same label
EXPAND = (30, 18)  # a 星海拾光 label read only by the row read is tapped by its box widened by this much each side
# 朝夕心愿's labels (about 72 x 37) read less reliably in a tight box: the slot box missed one the row read found on the
# first device run (lead 60, 2026-12-10 11:19, nothing sent), lead 59's probe taps used boxes of 200 x 130 there (3 of
# 3 read on both frames). A 朝夕心愿 label is tapped by a box of this size around its centre (inside ROW).
WIDE_TAP = {daily.ZHAOXI: (200, 130)}
RECHECK = 3.0  # after a refused tap: how long unsettled or voided frames are waited through for the view
# The description panel (WISH_DETAIL, the quote's author, its own 立即前往 at [1076,678,105,30]) changes with the wish:
# its text says 「前往星海，……」 (DAILY_WORDS reads 前往 in it, lead 59's 星海拾光 frames). 星光小铺 [37,668,75,22] lies
# left of it and is compared.
PANEL = (330, 580, 950, 140)
# A label hanging beside the score reads as one row with it (「20200」, 「2280」 on 12-10, the score 200): a block of
# four to six digits in this box around the pointer's row is reported as a wish label not read.
BESIDE_SCORE = (1000, -35, 180, 70)
# 朝夕心愿's right-hand shell at the score 200 (page lead 65, offline on the 15 saved 朝夕心愿 frames of 12-10 10:55-11:22
# with the score 200): its grey label digits lie at y 341-355, the score's white digits at y 353-367 (lead 63's
# measure). Read in this box, which ends above the score's digits (y 299-352, x 960-1150; the label's last 3 rows cut),
# OCR finds the label alone as 「200」 at [1040-1067, 330-332, 49-82, 19-21] on all 15 (the box of lead 63's plan,
# (1000, 314, 140, 38), read it as the whole box on 11 of 15). A label read there is exempt from SCORE_BAND, needs
# exactly one label in this box and is tapped by this box (its centre lies about 13 px above the score's digits).
SHELL = {daily.ZHAOXI: {200: (960, 299, 190, 53)}}
SELECT_WAIT = 5.0
MAX_TAPS = 10  # per tab, both passes together
PASSES = 2  # a second look after the taps: the first selected wish's label reads once it no longer glows


@dataclass(frozen=True)
class Label:
    value: int
    box: tuple
    roi: tuple
    shell: bool = False  # read in the SHELL box (exempt from SCORE_BAND there)


@dataclass
class Entry:
    """One wish: its label's value (None: not read), its card (wish_rules.Card; None: no description read), and why
    it stayed unread."""
    value: int | None
    card: object = None
    unread: str = ""
    selected_first: bool = False


@dataclass
class Reading:
    mode: str
    score: int | None
    entries: list = field(default_factory=list)
    unread: list = field(default_factory=list)  # reasons for labels seen and not read
    taps: int = 0
    refused: list = field(default_factory=list)  # values of labels seen whose tap frames did not read them


def _centre(box):
    return box[0] + box[2] / 2, box[1] + box[3] / 2


def _same_place(a, b) -> bool:
    (ax, ay), (bx, by) = _centre(a), _centre(b)
    return abs(ax - bx) <= SAME_PLACE and abs(ay - by) <= SAME_PLACE


def _inside(box, roi) -> bool:
    return box[0] >= roi[0] and box[1] >= roi[1] and box[0] + box[2] <= roi[0] + roi[2] \
        and box[1] + box[3] <= roi[1] + roi[3]


def allowed_box(box, score, shell=False) -> bool:
    """A label's box at a label's size, left of the circle column, inside the wish row and (with a score shown)
    outside the band beside the pointer's row; ``shell``: read in the SHELL box (labels_in checks that), neither of
    the last two."""
    x, y, w, h = box
    if not (LABEL_W[0] <= w <= LABEL_W[1] and LABEL_H[0] <= h <= LABEL_H[1]) or x + w > COLUMN_LEFT:
        return False
    if shell:
        return True
    if not _inside(box, ROW):
        return False
    if score:
        row = daily.CIRCLE_YS[score // 100 - 1]
        if x + w > SCORE_BAND_LEFT and y - SCORE_BAND < row < y + h + SCORE_BAND:
            return False
    return True


def labels_in(recognize, roi, score, shell=False):
    """The labels read in ``roi`` (OCR blocks reading exactly 100/200/300 at an allowed box; ``shell``: ``roi`` is the
    SHELL box), or None when the read could not run."""
    result = recognize(actions.EXPOSED_TEXT, {"roi": list(roi)})
    if result is None:
        return None
    found = []
    for text, box in actions._blocks(result):
        if LABEL_TEXT.fullmatch(text) and _inside(box, roi) and tuple(box) != tuple(roi) and allowed_box(box, score, shell) \
                and not any(_same_place(box, seen.box) for seen in found):
            found.append(Label(int(text), tuple(box), tuple(roi), shell))
    return found


def find_labels(recognize, mode, score):
    """Every label on this frame: each slot's box first, then the whole row (a label there not already read in a
    slot is tapped by its own box, widened), then the SHELL box (exactly one label there, tapped by that box). None
    when a read could not run."""
    found = []
    for roi in SLOTS[mode]:
        read = labels_in(recognize, roi, score)
        if read is None:
            return None
        if len(read) == 1:  # two labels in one slot's box: neither is that slot's
            found.extend(label for label in read if not any(_same_place(label.box, seen.box) for seen in found))
    row = labels_in(recognize, ROW, score)
    if row is None:
        return None
    for label in row:
        if not any(_same_place(label.box, seen.box) for seen in found):
            x, y, w, h = label.box
            roi = (max(ROW[0], x - EXPAND[0]), max(ROW[1], y - EXPAND[1]), w + 2 * EXPAND[0], h + 2 * EXPAND[1])
            found.append(Label(label.value, label.box, roi))
    if mode in WIDE_TAP:
        found = [Label(label.value, label.box, wide_roi(label.box, WIDE_TAP[mode])) for label in found]
    box = SHELL.get(mode, {}).get(score)
    if box is not None:
        shell = labels_in(recognize, box, score, shell=True)
        if shell is None:
            return None
        if len(shell) == 1 and not any(_same_place(shell[0].box, seen.box) for seen in found):
            found.extend(shell)
    return sorted(found, key=lambda label: (_centre(label.box)[0], label.box[1]))


def wide_roi(box, size):
    """A box of ``size`` around ``box``'s centre, moved inside ROW."""
    (cx, cy), (w, h) = _centre(box), size
    x = min(max(ROW[0], round(cx - w / 2)), ROW[0] + ROW[2] - w)
    y = min(max(ROW[1], round(cy - h / 2)), ROW[1] + ROW[3] - h)
    return x, y, w, h


def buttons(recognize):
    """The DAILY_WORDS labels read outside the description panel (PANEL), sorted (None: the check could not run)."""
    result = recognize(daily.DAILY_WORDS)
    if result is None:
        return None
    if not getattr(result, "hit", False):
        return ()
    rows = []
    for row in pages._rows(result):
        box = [int(v) for v in getattr(row, "box", None) or []]
        if len(box) == 4 and not _inside(box, PANEL):
            rows.append(re.sub(r"\s", "", str(getattr(row, "text", "") or "")))
    return tuple(sorted(rows))


def beside_score(recognize, score) -> bool:
    """Whether a wish label reads as one row with the score (BESIDE_SCORE)."""
    if not score:
        return False
    row = daily.CIRCLE_YS[score // 100 - 1]
    x, dy, w, h = BESIDE_SCORE
    result = recognize(actions.EXPOSED_TEXT, {"roi": [x, row + dy, w, h]})
    return result is not None and any(re.fullmatch(r"\d{4,6}", text) for text, _box in actions._blocks(result))


def signature(mode, text):
    """``(card, key)`` of a description with ``mode``'s rules, as daily.wish_signature; None for a bell notice."""
    from android import wish_rules
    if wish_rules.bell_notice(text):
        return None
    card = wish_rules.classify(mode, text, 0)
    return card, (card.rule.key if card.rule else re.sub(r"\s+", "", text), card.remaining)


class WishStop(daily.Stop):
    """After a selection tap, the page did not stay a plain selection (a layer, a new button, the page changed): the
    designed stop; daily.run leaves by the page's own guarded back arrows (orchestrator 12-10, rule 2)."""


class Changed(Exception):
    """The page is not (or no longer) the view the reading started from, while no selection tap is waiting to be
    judged: the reading ends there (orchestrator 12-10, rule 1: a wish not read is never a task stop)."""

    def __init__(self, what, frame):
        super().__init__(what)
        self.frame = frame


KIND_WORDS = {"layer": "出现了奖励层", "calendar": "回到了奇想日历", "mixed": "换了页签", "view": "积分、圆圈或页签变了"}


def read_selected(rt, mode, before, base):
    """The description the panel shows: the same signature on two frames SETTLE_SECONDS apart, each showing exactly
    ``before`` with the buttons ``base``; within SELECT_WAIT. ``(card, steady, frame)``: card None when no two reads
    agreed; steady False when fewer than two such frames came (the page did not stay the view); frame the last one
    looked at. None when the run stopped. A frame of another screen, tab, score or circles raises Changed (only
    "unsettled" 每日灵感 frames, OCR flicker of the score or a tab, and frames voided by a focus change are waited
    through)."""
    deadline = time.monotonic() + SELECT_WAIT
    first, steady, frame = None, 0, None
    while time.monotonic() < deadline:
        requested = time.monotonic()
        kind, view, frame, _screen, recognize = daily.look(rt)
        if kind is None:
            return None
        if kind not in ("invalid", "unsettled"):
            if kind != "view" or view != before:
                raise Changed(KIND_WORDS.get(kind, "不再是每日灵感"), frame)
            if buttons(recognize) == base:
                steady += 1
                text = daily.read_wish(recognize)
                found = signature(mode, text) if text else None
                if found is not None and first is not None and found[1] == first[0][1] \
                        and requested - first[1] >= daily.SETTLE_SECONDS:
                    return found[0], True, frame
                if found is None or first is None or found[1] != first[0][1]:
                    first = (found, requested) if found is not None else None
        if not rt.pause(.35):
            return None
    return None if rt.stopped else (None, steady >= 2, frame)


def raw_blocks(recognize, roi):
    """Every text block read in ``roi`` (text, box), for the detail lines only (the wish row: no UID there)."""
    result = recognize(actions.EXPOSED_TEXT, {"roi": list(roi)})
    return None if result is None else actions._blocks(result)


def tap_label(rt, mode, label, before, base, binding) -> bool | None:
    """One tap on ``label``: True once sent; False when its tap frames did not show it as a target (the page not
    exactly the view, other buttons, the label not read exactly once in its box, a danger word near it, the binding
    void: nothing sent) and a fresh frame then shows the view; None when the run stopped. Changed when, nothing sent,
    the page then is no longer the view."""
    def accept(frame, recognize):
        failed = refusal(frame, recognize)
        if failed:
            rt.log(f"wish tap refused {daily.NAMES[mode]} {label.value} {list(label.roi)}: {failed}", detail=True)
        return not failed

    def refusal(frame, recognize):
        if not binding.valid(rt):
            return "binding"
        if daily.read_view(frame, recognize) != before:
            return "view"
        if buttons(recognize) != base:
            return "buttons"
        found = labels_in(recognize, label.roi, before.score, label.shell)
        if found is None or len(found) != 1 or found[0].value != label.value:
            return f"labels {None if found is None else [(item.value, list(item.box)) for item in found]} " \
                   f"raw {raw_blocks(recognize, label.roi)}"
        word = daily.daily_word_near(recognize, found[0].box)
        if word:
            return f"danger word near the label: {word}"
        return None
    sent_before = daily.sent_inputs()
    try:
        sent = pages.tap_on_page(rt, daily.TITLE, LABEL, override={"roi": list(label.roi), "expected": f"^{label.value}$"},
                                 retry=True, exact=True, accept=accept)
    except pages.FrameMismatch as error:  # raised only before the send
        if daily.sent_inputs() != sent_before:
            raise
        seen = view_now(rt, mode, before)
        return None if seen is None else False
    return True if sent else None


def view_now(rt, mode, before):
    """``(frame, recognize)`` of the first fresh frame showing exactly ``before``, waiting through unsettled and voided
    frames up to RECHECK; None when the run stopped; Changed on any other frame."""
    deadline = time.monotonic() + RECHECK
    while True:
        kind, view, frame, _screen, recognize = daily.look(rt)
        if kind is None:
            return None
        if kind == "view" and view == before:
            return frame, recognize
        if kind not in ("invalid", "unsettled") or time.monotonic() >= deadline or not rt.pause(.35):
            if rt.stopped:
                return None
            raise Changed(KIND_WORDS.get(kind, "不再是每日灵感") if kind not in ("invalid", "unsettled")
                          else "一直没有稳定", frame)


def scan(rt, mode, before, binding) -> Reading | None:
    """Read every wish of ``mode``'s tab from the settled view ``before`` (module docstring). None when the run
    stopped. Whatever cannot be read ends as 「没读到」 in the reading (the page changed with no selection waiting to
    be judged: the reading ends, the task goes on; its claims check their own frames). WishStop only after a
    selection tap whose page did not stay a plain selection."""
    reading = Reading(mode, before.score)
    try:
        return _scan(rt, mode, before, binding, reading)
    except Changed as error:
        reading.unread.append(f"读的时候页面{error}，其余的心愿没有读")
        rt.log(f"wish reading ended {daily.NAMES[mode]}: {error}", detail=True)
        return reading


def _scan(rt, mode, before, binding, reading):
    seen = view_now(rt, mode, before)
    if seen is None:
        return None
    frame, recognize = seen
    base = buttons(recognize)
    if base is None:
        reading.unread.append("检查不了页面上的按钮，心愿没有读")
        return reading
    got = read_selected(rt, mode, before, base)
    if got is None:
        return None
    first = Entry(None, got[0], "" if got[0] else "说明栏读不稳", selected_first=True)
    if got[0] is not None and got[0].rule is None:
        unknown(rt, mode, got[2])
    reading.entries.append(first)
    if not got[1]:
        reading.unread.append("页面一直没有稳定，心愿没有读")
        return reading
    beside = beside_score(recognize, before.score)
    shell_seen = []  # whether any pass found the shell's label (SHELL)
    try:
        return _passes(rt, mode, before, binding, reading, base, shell_seen)
    finally:
        if beside and not shell_seen:
            reading.unread.append("积分旁边一个心愿的分值标签和积分连成一行，读不出")


def _passes(rt, mode, before, binding, reading, base, shell_seen):
    tapped = []  # label boxes tapped
    for number in range(PASSES):
        seen = view_now(rt, mode, before)
        if seen is None:
            return None
        frame, recognize = seen
        labels = find_labels(recognize, mode, before.score)
        rt.log(f"wish labels {daily.NAMES[mode]} pass {number + 1}: "
               f"{None if labels is None else [(item.value, list(item.box), list(item.roi)) for item in labels]} "
               f"slots {[raw_blocks(recognize, roi) for roi in SLOTS[mode]]}", detail=True)
        if labels is None:
            reading.unread.append("读不了心愿的分值标签")
            return reading
        if any(label.shell for label in labels):
            shell_seen.append(number)
        fresh = [label for label in labels if not any(_same_place(label.box, box) for box in tapped)]
        if not fresh:
            break
        for label in fresh:
            if reading.taps >= MAX_TAPS:
                reading.unread.append(f"{label.value} 分的标签（点的次数到了上限 {MAX_TAPS}）")
                continue
            tapped.append(label.box)
            sent = tap_label(rt, mode, label, before, base, binding)
            if sent is None:
                return None
            if not sent:
                reading.unread.append(REFUSED_TEXT.format(label.value))
                reading.refused.append(label.value)
                continue
            reading.taps += 1
            try:
                got = read_selected(rt, mode, before, base)
            except Changed as error:
                raise WishStop(f"{daily.NAMES[mode]}：点了 {label.value} 分心愿的分值标签之后{error}（读心愿只选中心愿，"
                               "不该有任何变化），照设计停下，没有再点", [error.frame]) from None
            if got is None:
                return None
            card, steady, after = got
            if not steady:
                raise WishStop(f"{daily.NAMES[mode]}：点了 {label.value} 分心愿的分值标签之后，页面没有在两张稳定的画面上"
                               "保持原样（可能多了按钮），照设计停下，没有再点", [after])
            attach(reading, label.value, card)
            if card is not None and card.rule is None:
                unknown(rt, mode, after)
    return reading


def unknown(rt, mode, frame):
    """A description no rule classifies: one frame kept as a local failure record (UIDs masked; the text is never
    written down; risk 320)."""
    rt.diagnostic(daily.WISH_UNKNOWN_STAGE, f"{daily.NAMES[mode]}的一个心愿说明读得稳，但上游的规则认不出是哪一种"
                                            "（只为诊断存一张帧，任务照常继续）", image=frame)


def attach(reading, value, card):
    """The description read after a tap on a ``value`` label: the first selected wish's own (its label, read once
    it stopped glowing), a wish already read under the same value (the same label floated: nothing new), one read
    under another value (the tap selected nothing new: unread), or a new wish."""
    if card is None:
        reading.unread.append(f"{value} 分的心愿（点了以后说明栏读不稳）")
        return
    key = signature(reading.mode, card.text)[1]
    for entry in reading.entries:
        if entry.card is None or signature(reading.mode, entry.card.text)[1] != key:
            continue
        if entry.selected_first and entry.value is None:
            entry.value = value
        elif entry.value != value:
            reading.unread.append(f"{value} 分的心愿（点了以后说明栏没有换）")
        return
    reading.entries.append(Entry(value, card))


# What Android can do per rule key (wish_rules), per tab: (code, the switch node when this task reads it, the text).
# A, B and the crystals run belong to other tasks: this task cannot tell whether their switch is on in the preset;
# what they did shows as a wish already done (the preset runs 挖掘 and 幻境 before these two tasks).
CAPABILITIES = {
    daily.ZHAOXI: {
        "photo": ("C", "MaaNikki_Android_ZhaoxiPhoto", "本任务的拍照开关 C（AndroidZhaoxiPhoto）"),
        "energy": ("A", None, "幻境任务的注入活跃能量开关 A（AndroidRealmSpend）"),
        "bless": ("A", None, "幻境任务的注入活跃能量开关 A（AndroidRealmSpend；祝福闪光满了的时候游戏不注入）"),
        "dig": ("B", None, "挖掘任务的再次挖掘开关 B（AndroidDigRepeat；它算不算一次挖掘还没在设备上验证过）"),
        "monster": ("M", "MaaNikki_Android_ZhaoxiMonster", "本任务的魔物试炼开关（AndroidZhaoxiMonster；快速挑战「攀越」一次，40 活跃能量）"),
        "jihua": ("J", "MaaNikki_Android_ZhaoxiJihua", "本任务的素材激化开关（AndroidZhaoxiJihua；激化一份「闪亮泡泡」，10 活跃能量 + 一个纽扣松果或小绵菊）"),
    },
    daily.XINGHAI: {
        "photo": ("C", "MaaNikki_Android_XinghaiPhoto", "本任务的拍照开关 C（AndroidXinghaiPhoto）"),
        "like": ("D", "MaaNikki_Android_XinghaiLike", "本任务的点赞开关 D（AndroidXinghaiLike）"),
        "crystal": ("结晶", None, "星光结晶（预览）任务（不在预设里）"),
        "bell": ("结晶", None, "星光结晶（预览）任务（它在星忆晶树摇一次铃；不在预设里）"),
    },
}
FORBIDDEN_KEYS = {"chat": "聊天，我们的规则不许"}
APPROVAL_KEYS = {"clothes": "要花材料，没有维护者批准"}
ENERGY_STATED = re.compile(r"\d+\s*[/／]\s*\d+")


REFUSED_TEXT = "{} 分的标签（要点的时候没读到）"


def matched(reading):
    """The first selected wish taken as the owner of the one refused label (its label glows and reads badly; device
    12-10, three times), under a strict match only (orchestrator 12-10): the reading's only unread item is exactly one
    refused label; every read wish but that first selected one has its label; that one's description was read, is
    classified, unfinished, and upstream's value for it equals the refused label's value as read on the scan frame.
    The entry, else None (then the label stays 「没读到」)."""
    if len(reading.refused) != 1 or reading.unread != [REFUSED_TEXT.format(reading.refused[0])]:
        return None
    if any(entry.card is None for entry in reading.entries):
        return None
    unlabelled = [entry for entry in reading.entries if entry.value is None]
    if len(unlabelled) != 1 or not unlabelled[0].selected_first:
        return None
    rule, card = unlabelled[0].card.rule, unlabelled[0].card
    if rule is None or card.remaining == 0 or rule.score != reading.refused[0]:
        return None
    return unlabelled[0]


def worth(entry):
    """``(points, read)``: the label's value, else the rule's (upstream's) score, else 0."""
    if entry.value is not None:
        return entry.value, True
    rule = getattr(entry.card, "rule", None)
    return (rule.score, False) if rule is not None else (0, False)


def progress(card) -> str:
    if card.rule is not None and card.rule.key == "energy" and card.remaining and not ENERGY_STATED.search(card.text):
        return f"，要求消耗 {card.remaining} 活跃能量（已经用掉多少没读到）"
    return "，已完成" if card.remaining == 0 else f"，还差 {card.remaining}" if card.remaining is not None else ""


def capability(mode, card):
    """``(code, switch, text)`` for an unfinished wish; code None when Android cannot do it."""
    rule = card.rule
    if rule is None:
        return None, None, "认不出是哪一种心愿（上游的规则里也没有）"
    if rule.key in CAPABILITIES[mode]:
        return CAPABILITIES[mode][rule.key]
    if rule.key in FORBIDDEN_KEYS:
        return None, None, f"安卓不做（{FORBIDDEN_KEYS[rule.key]}）"
    upstream = f"上游能做（{rule.label}）" if rule.executor else "上游也不做"
    extra = f"；{APPROVAL_KEYS[rule.key]}" if rule.key in APPROVAL_KEYS else ""
    return None, None, f"安卓还不能做（{upstream}{extra}）"


# This task's acting switches (CAPABILITIES' codes) and their words: (noun, done today, skipped, acting).
ACTS = {"C": ("拍照", "拍过", "没有拍", "拍一张"), "D": ("点赞", "点过赞", "没有点赞", "点一个赞"),
        "M": ("魔物试炼", "挑战过", "没有挑战", "快速挑战一次"),
        "J": ("素材激化", "激化过", "没有激化", "激化一份")}
# Switches that spend 活跃能量 act only on a wish read that asks for them (the orchestrator 12-11): a wish not read is
# no reason to spend.
STRICT = frozenset({"M", "J"})


def open_wishes(reading, code, known=False) -> list:
    """The entries read as unfinished wishes that switch ``code`` fulfils (by CAPABILITIES): what ``wanted`` acts on
    first. ``known``: only those whose progress left was read (a positive number; None is unknown, not open), what
    lets the photo be taken again after a press whose preview was not seen (photo.retake)."""
    return [entry for entry in reading.entries if entry.card is not None and
            capability(reading.mode, entry.card)[0] == code and entry.card.remaining != 0
            and (not known or (isinstance(entry.card.remaining, int) and entry.card.remaining > 0))]


def wanted(reading, code) -> tuple[bool, str]:
    """``(act, line)``: whether this task's switch ``code`` (C the photo, D the like; the caller has it on) acts on
    this run, by the wishes read on its page (orchestrator 12-10), and the report line saying why. An unfinished wish it
    fulfils read (by CAPABILITIES, upstream's rule keys): act. Else a finished one read (ticked, 0 left): skip. Else
    any wish not read, or read and not classified: act as before (the switch is the user's consent), the line names
    what was not read (a STRICT code: skip). Else skip: no wish needs it. Acting still skips on today's record (android.photo, lookbook)."""
    name = daily.NAMES[reading.mode]
    noun, done, skipped, acting = ACTS[code]
    fulfils = [entry for entry in reading.entries if entry.card is not None and
               capability(reading.mode, entry.card)[0] == code]
    open_ = open_wishes(reading, code)
    if open_:
        labels = "、".join(f"「{entry.card.rule.label}」" for entry in open_)
        return True, f"{name}：今天有需要{noun}的心愿（{labels}），开关开着，{acting}（今天{done}就跳过）。"
    if fulfils:
        return False, f"{name}：今天需要{noun}的心愿已经完成，{skipped}。"
    unsure = [] if matched(reading) is not None else list(reading.unread)
    unsure += ["一开始选中的心愿说明栏没读到" for entry in reading.entries if entry.card is None]
    unsure += ["一个心愿认不出是哪一种" for entry in reading.entries
               if entry.card is not None and entry.card.rule is None and entry.card.remaining != 0]
    if unsure and code in STRICT:
        return False, (f"{name}：没有读到需要{noun}的心愿（有心愿没读到：{'；'.join(unsure)}）；这一步要花活跃能量，"
                       f"只在读到需要它的心愿时做，{skipped}。")
    if unsure:
        return True, (f"{name}：有心愿没读到（{'；'.join(unsure)}），不知道它要不要{noun}；开关开着，照常{acting}"
                      f"（今天{done}就跳过）。")
    return False, f"{name}：今天没有需要{noun}的心愿，{skipped}。"


def report(reading, switch_on) -> list[str]:
    """The plan as the task's report lines (Chinese). ``switch_on(node)``: whether this task's switch is on."""
    name, mode = daily.NAMES[reading.mode], reading.mode
    lines = [f"{name}今天的心愿（读到 {sum(e.card is not None for e in reading.entries)} 个，读的时候点了 {reading.taps} 次"
             "分值标签，只是选中，不做心愿）："]
    on, off, none = [], {}, []
    owner = matched(reading)
    for entry in reading.entries:
        if entry.card is None:
            lines.append(f"· 一开始选中的心愿：说明栏{entry.unread or '没读到'}")
            continue
        points, read = worth(entry)
        value = f"{points} 分" if read else f"{points} 分（分值按位置和上游规则对上）" if entry is owner else \
            (f"约 {points} 分（标签没读到，按上游的规则）" if points else "分值没读到")
        label = entry.card.rule.label if entry.card.rule else "认不出"
        head = f"· {value}「{label}」{progress(entry.card)}"
        if entry.card.remaining == 0:
            lines.append(f"{head}")
            continue
        code, switch, text = capability(mode, entry.card)
        if code is None:
            none.append((label, points))
            lines.append(f"{head}：{text}")
        elif switch is not None and switch_on(switch):
            on.append(points)
            lines.append(f"{head}：{text}，这次开着（读完心愿以后任务会做；今天已经做过就跳过）")
        else:
            off.setdefault(code, [text, 0])[1] += points
            state = "这次关着" if switch is not None else "这个任务看不到它开没开；这次的结果看那一项的报告"
            lines.append(f"{head}：{text}，{state}")
    lines.append("· 打勾的心愿已完成，不显示分值标签，没有点。")
    first = next((entry for entry in reading.entries if entry.selected_first), None)
    rule = getattr(getattr(first, "card", None), "rule", None)
    if owner is not None:  # its refused label is matched to it: not 「没读到」
        reading = replace(reading, unread=[])
    elif first is not None and first.value is None and rule is not None and rule.score in reading.refused:
        # The first selected wish's label glows and reads badly: a refused label of its value is most likely its own
        # (device 12-10 11:46, both tabs), already reported above from the panel.
        own = f"{rule.score} 分的标签（要点的时候没读到）"
        reading = replace(reading, unread=[f"{rule.score} 分的标签（要点的时候没读到；多半就是一开始选中、标签发光的那个"
                                           f"「{rule.label}」）" if text == own else text for text in reading.unread])
    if reading.unread:
        lines.append(f"· 没读到：{'；'.join(reading.unread)}。")
    if reading.score is None:
        lines.append("积分被奖励预览挡住，没有算能到多少分。")
        return lines
    now = reading.score
    reach_on = min(500, now + sum(on))
    sums = f"积分现在 {now}；这次开着的开关能做到 {reach_on}"
    if off:
        reach_off = min(500, reach_on + sum(points for _text, points in off.values()))
        names = "、".join(f"{code}（{points} 分）" for code, (_text, points) in off.items())
        sums += f"；再打开 {names}，最多到 {reach_off}"
    if none:
        sums += f"；安卓还做不了：{'、'.join(f'{label}（{points} 分）' for label, points in none)}"
    lines.append(sums + "。")
    return lines
