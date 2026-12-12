"""美鸭梨挖掘 (MaaNikki_Dig) on the Android client: open the dig page, read the queue, report it (an empty or a digging
queue is a success), or harvest a finished one (一键收获, then 确认收获 on the choice, or 再次挖掘 with the
AndroidDigRepeat switch on) and read the queue again; else go back.

HUD -> 美鸭梨 menu (a strict tap on the duck) -> the menu's 「美鸭梨挖掘」 entry -> the dig page, recognised by its own
title (exactly 「美鸭梨挖掘」) and the 「挖掘队列」 header with a readable counter -> read the queue on two fresh frames at
least SETTLE_SECONDS apart -> back to the HUD (strict back-arrow taps). Nothing on the dig page is ever tapped except its
back arrow and, on a finished queue, 一键收获 and then the choice's 确认收获 (再次挖掘 only with the switch on; below):
never the page's 挖掘 button, 选择物资, the hour pills or 消耗. The game account is told on the HUD before the duck (account.identify, nothing sent); only the harvest needs it. The PC flow (Gameplay.dig) is not
used: it taps the gather check mark and, by default, 再次挖掘, and reports the dig targets to the statistics service;
none of that runs here (this module does not import the statistics code). The PC's options (DigRepeat) are not read:
an Android start submits empty options.

What the saved frames show (1280x720; phase A survey, 2026-11-25, never run through this code on the device): on the
menu (page 1 of 2) the entry's label 「美鸭梨挖掘」 reads at ~[326,347,108,25] under its icon (the survey opened the page
by a tap on the icon at (381,335); this flow taps the label, as the PC does: not seen on the device yet). The dig page:
back arrow ~(56,41), title 「美鸭梨挖掘」 [92,25,137,33] read as one OCR row; right column 「挖掘队列」 ~[1153,88,80,19],
the counter 「(0/4)」 ~[1162,107,62,23], two empty slots and two locked ones (centres x 1197, y 197/292/387/482); the
centre holds 「！选择物资」 [780,406,109,32], 「消耗」 [809,533,52,26], hour pills (OCR reads 「小时」 under two of them) and
the 「挖掘」 button, its label read as a row of its own at [797,639,73,39]. That frame's queue was empty.

The queue is classified on each frame by its whole evidence only (classify; game 3.0.1 frames of 2026-12-05):
- empty: the counter reads 0 of 4 (the surveyed four-slot layout), no harvest-like word (收获, 领取, 再次挖掘, ...)
  anywhere, no countdown, no 一键收获, every slot plain (dark, or the grey lock: no icon);
- digging (p7/s6-0224, 02:29): n of 4 with n > 0, a time left (H:MM:SS) under at least one slot and none elsewhere in
  the column, nothing harvest-like, no 一键收获: reported with the longest time left, a success;
- harvestable (p7/s4-0104, 01:05): n of 4 with n > 0, the round 一键收获 button's caption once in its place, nothing
  else harvest-like, no countdown.
Empty and digging count only when two reads agree; a dig-page frame on the way back that contradicts them overturns
the outcome (Later). Anything else is reported without any tap and its frame saved for the survey, unfinished.

The harvest (harvest): one tap on the 一键收获 icon (tap_harvest: pages.tap_on_layer with the page's whole state on
both tap frames, the point verified on each, the shared forbidden words and DIG_WORDS checked around the whole button,
the caption's own row excepted), only for an account told at the start whose record (PendingHarvest, written before
the tap) holds no unlanded harvest. What follows (finish_harvest) is fitted on device slot 1's frames (2026-12-05,
one harvest): the choice dialog 「挖掘产出」 identified by itself, 确认收获 tapped, the dig page back with the queue empty
(no reward layer; the layer stays a tolerated branch), the queue read again on two frames. This code path has run on
the device only as the probe's steps, not as the task end to end. With the AndroidDigRepeat switch (off by default)
再次挖掘 is tapped instead: written from upstream's flow, never run on the device. After a harvest only an empty or a
digging queue goes back to the HUD; any other read stops on the dig page with its frame saved (plan risk 302).

Every tap goes through the shared strict helpers (pages.tap_duck for the duck, pages.tap_on_page with retry=False for
the menu entry and the back arrows: decided and confirmed on fresh focus-checked frames, the shared forbidden words)
and also this task's own words (DIG_WORDS: 再次挖掘, 选择物资, 消耗, the button's 「挖掘」 matched as a whole row so the
title and 「挖掘队列」 do not trip it, 小时, ...): one of them within pages.FORBIDDEN_MARGIN of the target (the whole duck
for the duck) on either tap frame refuses the tap and stops all input. A positively recognised unexpected screen (the
quit dialog, an unknown popup, another page) stops with that frame saved; waits forgive only frames on which nothing
is recognised yet (briefly), frames of the state being left and frames not settled yet (the same page or dialog with
what the step needs not read beside a scene particle, nothing contrary on it: read again within the step's own wait,
a tap still needing everything on both of its frames; 再次挖掘 excepted). Pages are compared by their whole title, whitespace
aside (pages.is_exactly). User messages are fixed texts: what OCR read (a refusing label, a page title, harvest-like
words) goes to the saved diagnostics only. No BACK key.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import re
import time

import cv2

from android import actions, claim_records, pages
from android.claim_records import RecordError

MENU, DIG = "美鸭梨", "美鸭梨挖掘"
MENU_DIG = "MaaNikki_Android_MenuDig"
QUEUE_HEADER = "MaaNikki_Android_DigQueueHeader"
QUEUE_COUNT = "MaaNikki_Android_DigQueueCount"
DIG_WORDS = "MaaNikki_Android_DigWords"
HARVEST_LIKE = "MaaNikki_Android_DigHarvestLike"
COUNTDOWN = "MaaNikki_Android_DigCountdown"
HARVEST_ALL = "MaaNikki_Android_DigHarvestAll"  # the name scripts/android/probe.py's survey target reads it by
NODES = (MENU_DIG, QUEUE_HEADER, QUEUE_COUNT, DIG_WORDS, HARVEST_LIKE, COUNTDOWN, HARVEST_ALL)
# The shared 「恭喜获得」 layer's texts (android_monthly.json): positive evidence that a frame is no mere transition.
LAYER_TITLE, LAYER_HINT = "MaaNikki_Android_RewardLayerTitle", "MaaNikki_Android_RewardLayerHint"

COUNT_TEXT = re.compile(r"^[(（]?\s*(\d+)\s*[/／]\s*(\d+)\s*[)）]?$")
# The queue slots (centres on the saved frame) and how much of a SLOT_HALF*2 square around each may be bright for the
# slot to look plain: empty slots 0.000, locked ones (the grey lock) 0.107 and 0.112; material icons on the same frame
# 0.77-0.87 (pale ones included, so brightness, not saturation).
SLOTS = ((1197, 197), (1197, 292), (1197, 387), (1197, 482))
SLOT_HALF = 22
SLOT_BRIGHT_V = 150
SLOT_PLAIN = .25
SETTLE_SECONDS = 1.0
OPEN_WAIT = 5
TRANSITION_ALLOWANCE = 1.5
BACK_STEPS = 4

# A queue still digging (p7/s6-0224, 02:29, game 3.0.1): the counter 「(4/4)」, every filled slot's icon with its time
# left under it, 「19:10:52」 read by COUNTDOWN at y 221/315/410/506 (box centres 33-35 px below the slot centres), no
# 一键收获 and no harvest-like text. A countdown counts only centred COUNTDOWN_BELOW px below a slot, one per slot.
COUNTDOWN_TEXT = re.compile(r"^(\d{1,2}):([0-5]\d):([0-5]\d)$")
COUNTDOWN_BELOW = (22, 46)
# A finished queue (p7/s4-0104, 01:05): 「(4/4)」, no countdown, and the round 一键收获 button at the bottom right;
# its caption reads 「键收获」 ([1166,661,83,35] on the full frame, [1168,664,81,30] in HARVEST_ALL's roi: its top and
# left vary with whether 「一」 is read, its right and bottom edges do not). The button is tapped on its round icon
# (centre ~(1197,636), ~33 px in radius), HARVEST_FROM_LABEL from the caption box's bottom-right corner, as the probe's
# survey target aims (scripts/android/probe.py harvest_aim); the point must lie within CONFIRM_TOLERANCE of
# HARVEST_POINT on both tap frames. Its guard box is the icon's square joined with the caption box.
HARVEST_LABEL = re.compile(r"^一?键收获$")
HARVEST_POINT = (1197, 636)
HARVEST_FROM_LABEL = (52, 60)
HARVEST_HALF = 33
OWN_ROW_EDGE = 8  # a whole-frame row is the caption's own only with every box edge within this of HARVEST_ALL's box
# After the harvest tap: frames saved this many seconds apart (the first right after the tap's own pause), then stop.
AFTER_HARVEST_GAPS = (0, 1.5, 1.5)
# Per game account (android.account.record_path): the harvest tap sent and not yet seen to have landed (a later run
# that reads the queue empty or digging again clears it). Written right before the tap (RecordError: no tap).
PENDING_NAME = "dig_pending.json"
HARVEST_KEY = "harvest_all"
PENDING_BROKEN = ("美鸭梨挖掘的安卓收获记录（数据目录里的 config/android/accounts/<账号>/dig_pending.json）读不出或写不进去；"
                  "确认游戏里的挖掘已经收获过之后，删掉这个文件就会重置")


class Stop(Exception):
    """Something unexpected: report it and send nothing more (not even the way back). ``frames`` are saved."""

    def __init__(self, reason, frames=()):
        super().__init__(reason)
        self.frames = [frame for frame in frames if frame is not None]


# ---- this task's danger words ----

def dig_word_near(recognize, box) -> str | None:
    """A DIG_WORDS label (its full OCR box, read on the whole frame) within pages.FORBIDDEN_MARGIN of ``box``; a
    check that could not run counts as one."""
    result = recognize(DIG_WORDS)
    if result is None:
        return "检查不了要点的地方附近有没有危险按钮"
    if not getattr(result, "hit", False):
        return None
    for row in pages._rows(result):
        if pages._within_margin([int(v) for v in getattr(row, "box", None) or []], [int(v) for v in box]):
            return str(getattr(row, "text", "") or "危险按钮")
    return None


def guarded(node, check=None):
    """``accept(frame, recognize)`` for pages.tap_on_page: no DIG_WORDS label near the target ``node`` (refused as a
    guard, with that frame), no reward layer and no harvest choice (确认收获, 再次挖掘) read anywhere on the frame
    (layer_evidence, harvest_choice: the tap frame does not agree, so tap_on_page with retry=False stops with it; what
    follows a harvest tap was never seen and a later start must not tap a back arrow under it) and, when given,
    ``check(frame, recognize)``."""
    def accept(frame, recognize):
        result = recognize(node)
        if not actions._hit(result) or layer_evidence(recognize) or harvest_choice(recognize):
            return False
        word = dig_word_near(recognize, actions._box(result))
        if word:  # the label read goes to the diagnostic only (pages.diagnostic_reason)
            raise pages.GuardRefusal(pages.GUARD_TAP, frame, word)
        return check is None or bool(check(frame, recognize))
    return accept


# ---- the dig page ----

def _bright(frame, centre) -> float:
    x, y = centre
    patch = frame[y - SLOT_HALF:y + SLOT_HALF, x - SLOT_HALF:x + SLOT_HALF]
    value = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)[..., 2]
    return float((value > SLOT_BRIGHT_V).mean())


EMPTY, RUNNING, HARVEST, UNKNOWN = "empty", "running", "harvest", "unknown"
SETTLED = (EMPTY, RUNNING)  # the outcomes reported as such only when two reads agree (inspect)


@dataclass(frozen=True)
class View:
    """The dig page on one frame: the queue counter (None: not read, only on the way back), the harvest-like texts
    read anywhere, the slots (1-based) that do not look plain, ``kind`` (EMPTY, RUNNING, HARVEST or UNKNOWN: classify),
    ``left`` the longest time left read under a slot in seconds (RUNNING only) and ``button`` the 一键收获 caption's
    box (HARVEST only)."""
    count: int | None
    total: int | None
    harvest: tuple
    busy_slots: tuple
    kind: str = UNKNOWN
    left: int | None = None
    button: tuple | None = None

    @property
    def empty(self) -> bool:
        return self.kind == EMPTY

    def _counter(self) -> list:
        return [] if self.count is None else [f"队列 {self.count}/{self.total}"]

    def describe(self) -> str:
        """For the diagnostic: with the harvest-like texts as OCR read them."""
        parts = self._counter()
        if self.harvest:
            parts.append("读到「" + "」「".join(self.harvest) + "」")
        if self.busy_slots:
            parts.append("第 " + "、".join(map(str, self.busy_slots)) + " 格不是空的")
        if self.left is not None:
            parts.append(f"剩余 {clock(self.left)}")
        return "，".join(parts)

    def summary(self) -> str:
        """For the user: the counter and the slots, never the OCR'd texts."""
        parts = self._counter()
        if self.harvest:
            parts.append("读到像收获的文字")
        if self.busy_slots:
            parts.append("第 " + "、".join(map(str, self.busy_slots)) + " 格不是空的")
        return "，".join(parts)


def clock(seconds: int) -> str:
    """``seconds`` as the game shows a time left (H:MM:SS), built from the parsed numbers, not from OCR text."""
    return f"{seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"


def dig_page(screen) -> bool:
    return pages.is_exactly(screen, DIG)


def read_counts(recognize) -> list:
    """Every row QUEUE_COUNT read, each as ``(count, total)`` or None when it is no plausible counter; [] on a miss
    or a recognition that could not run."""
    result = recognize(QUEUE_COUNT)
    if not actions._hit(result):
        return []
    counts = []
    for text, _box in _box_rows(result):
        match = COUNT_TEXT.match(text.strip())
        value = None if match is None else (int(match.group(1)), int(match.group(2)))
        counts.append(value if value is not None and 0 <= value[0] <= value[1] <= 8 and value[1] > 0 else None)
    return counts


def read_count(recognize):
    """The queue counter ``(count, total)`` when every row QUEUE_COUNT read is that same plausible counter; None when
    nothing reads, a row is no counter or two rows disagree (counter_conflict)."""
    counts = read_counts(recognize)
    return counts[0] if counts and None not in counts and len(set(counts)) == 1 else None


def counter_conflict(recognize) -> bool:
    """Two different plausible counters read in the counter's place: positive evidence against any read outcome."""
    return len({value for value in read_counts(recognize) if value is not None}) > 1


def _box_rows(result) -> list:
    """``(text, box)`` of every row an OCR result read (none on a miss); a row without a four-number box is kept with
    an empty box, so that it can never pass for a row in a given place."""
    if not getattr(result, "hit", False):
        return []
    rows = []
    for row in pages._rows(result):
        box = [int(v) for v in getattr(row, "box", None) or []]
        rows.append((str(getattr(row, "text", "") or ""), box if len(box) == 4 else []))
    return rows


def countdowns(result) -> list | None:
    """The times left (seconds) read by COUNTDOWN, one per slot, each centred COUNTDOWN_BELOW px below a slot; None
    when any row read is not such a time in such a place, or two fall under one slot. [] on a miss."""
    seen, slots = [], set()
    for text, box in _box_rows(result):
        match = COUNTDOWN_TEXT.match(re.sub(r"\s", "", text))
        if match is None or not box:
            return None
        centre_x, centre_y = box[0] + box[2] / 2, box[1] + box[3] / 2
        slot = next((index for index, (x, y) in enumerate(SLOTS)
                     if abs(centre_x - x) <= SLOT_HALF * 2 and COUNTDOWN_BELOW[0] <= centre_y - y <= COUNTDOWN_BELOW[1]),
                    None)
        if slot is None or slot in slots:
            return None
        slots.add(slot)
        hours, minutes, seconds = (int(group) for group in match.groups())
        seen.append(hours * 3600 + minutes * 60 + seconds)
    return seen


def harvest_aim(label) -> tuple[list[int], list[int]]:
    """``(point, guard box)`` for the 一键收获 caption box ``label``: the point on the round icon above it
    (HARVEST_FROM_LABEL from the box's bottom-right corner) and the icon's square joined with the caption box."""
    x, y, w, h = label
    px, py = x + w - HARVEST_FROM_LABEL[0], y + h - HARVEST_FROM_LABEL[1]
    half = HARVEST_HALF
    icon = [px - half, py - half, 2 * half + 1, 2 * half + 1]
    x0, y0 = min(x, icon[0]), min(y, icon[1])
    return [px, py], [x0, y0, max(x + w, icon[0] + icon[2]) - x0, max(y + h, icon[1] + icon[3]) - y0]


def own_row(text: str, box, label) -> bool:
    """Whether a row read on the whole frame is the 一键收获 caption itself: wholly that caption (whitespace aside) in
    the caption's place (every edge within OWN_ROW_EDGE of ``label``, HARVEST_ALL's box). A merged row or another word
    over the caption is never its own."""
    if HARVEST_LABEL.fullmatch(re.sub(r"\s", "", text)) is None or len(box) != 4 or label is None:
        return False
    edges = lambda b: (b[0], b[1], b[0] + b[2], b[1] + b[3])  # noqa: E731
    return all(abs(a - b) <= OWN_ROW_EDGE for a, b in zip(edges(box), edges(label)))


def harvest_button(result) -> list | None:
    """The 一键收获 caption's box when HARVEST_ALL read it exactly once and the icon's point lies within
    actions.CONFIRM_TOLERANCE of HARVEST_POINT; else None."""
    rows = _box_rows(result)
    if len(rows) != 1 or not rows[0][1]:
        return None
    point, _guard = harvest_aim(rows[0][1])
    return rows[0][1] if actions._near(point, list(HARVEST_POINT)) else None


def classify(counted, harvest_rows, timers, buttons, busy) -> tuple[str, int | None, list | None]:
    """``(kind, left, button)`` of a queue read on one frame (``counted``: read_count; ``harvest_rows``, ``timers``,
    ``buttons``: the HARVEST_LIKE, COUNTDOWN and HARVEST_ALL results; ``busy``: busy_slots). Only the surveyed
    four-slot layout is ever classified, and each kind only on its whole evidence:
    EMPTY: 0 of 4, nothing harvest-like, no countdown, no 一键收获, every slot plain (the 2.11 frame);
    RUNNING: n of 4 with n > 0, at least one and at most n countdowns, each in its place (countdowns), nothing
    harvest-like, no 一键收获 caption (the 02:29 frames);
    HARVEST: n of 4 with n > 0, the 一键收获 caption once in its place (harvest_button), no harvest-like text but that
    caption's own row (own_row), no countdown read at all (the 01:05 frames);
    UNKNOWN: anything else (a counter not read, a total other than 4, a countdown beside a harvest button, ...)."""
    if counted is None or counted[1] != len(SLOTS):
        return UNKNOWN, None, None
    count = counted[0]
    rows = _box_rows(harvest_rows)
    times = countdowns(timers)
    captions = _box_rows(buttons)
    if count == 0:
        plain = not rows and times == [] and not captions and not busy
        return (EMPTY if plain else UNKNOWN), None, None
    if not rows and not captions and times and len(times) <= count:
        return RUNNING, max(times), None
    button = harvest_button(buttons)
    if button is not None and times == [] and all(own_row(text, box, button) for text, box in rows):
        return HARVEST, None, tuple(button)
    return UNKNOWN, None, None


def read_queue(recognize):
    """``(counted, harvest, timers, buttons)``: the queue's recognitions on one frame, or None when the queue header
    is not read or any of them could not run (the counter may be unread: None)."""
    if not actions._hit(recognize(QUEUE_HEADER)):
        return None
    counted = read_count(recognize)
    found = [recognize(node) for node in (HARVEST_LIKE, COUNTDOWN, HARVEST_ALL)]
    if any(result is None for result in found):
        return None
    return (counted, *found)


def view_of(queue, frame) -> View:
    counted, harvest, timers, buttons = queue
    busy = busy_slots(frame)
    kind, left, button = classify(counted, harvest, timers, buttons, busy)
    return View(*(counted or (None, None)), _texts(harvest), busy, kind, left, button)


def read_view(screen, frame, recognize) -> View | None:
    """The queue on one frame, or None when it is not the settled dig page (the title not exactly 「美鸭梨挖掘」, no
    「挖掘队列」 header, a counter that does not read, a check that could not run)."""
    if not dig_page(screen):
        return None
    queue = read_queue(recognize)
    if queue is None or queue[0] is None:
        return None
    return view_of(queue, frame)


def busy_slots(frame) -> tuple:
    return tuple(index + 1 for index, centre in enumerate(SLOTS) if _bright(frame, centre) > SLOT_PLAIN)


def _texts(result) -> tuple:
    return tuple(str(getattr(row, "text", "") or "") for row in pages._rows(result)) \
        if getattr(result, "hit", False) else ()


def contradicts(settled, view, timers, captioned) -> bool:
    """Whether a dig-page frame seen on the way back (``view``: its queue, the counter possibly unread; ``timers``:
    countdowns of what COUNTDOWN read, None when a row is not a time in its place; ``captioned``: HARVEST_ALL read
    something) is evidence against the outcome ``settled`` (the View two reads agreed on): for EMPTY a counter that
    reads other than 0 of 4, harvest-like text, a countdown, a 一键收获 caption or a slot that does not look plain; for
    RUNNING a counter that reads other than the settled one, harvest-like text, a 一键收获 caption, a countdown out of
    its place or more countdowns than the settled count. A counter not read yet is no evidence by itself."""
    counted = None if view.count is None else (view.count, view.total)
    if settled.kind == EMPTY:
        return (counted is not None and counted != (0, len(SLOTS))) or bool(view.harvest) or bool(view.busy_slots) \
            or timers != [] or captioned
    return (counted is not None and counted != (settled.count, settled.total)) or bool(view.harvest) or captioned \
        or timers is None or len(timers) > settled.count


def contradiction(settled, frame, recognize, slots=True, exact=False) -> View | None:
    """The queue on a frame (counter possibly unread) when it contradicts ``settled`` (contradicts, or any plausible
    counter read in the counter's place other than the settled one, whatever else that place reads), else None; ``slots``: the slots' brightness counts too (only on frames titled
    exactly as the dig page: a frame on which nothing is recognised may be bright anywhere). A recognition that could
    not run is no evidence here (the callers' own checks refuse such frames). ``exact`` (after 再次挖掘, whose result
    is tied to the slots read: Codex p8-spend-r3, 2): with ``slots``, busy slots other than a running ``settled``'s
    contradict it too."""
    counted = read_count(recognize)
    view = View(*(counted or (None, None)), _texts(recognize(HARVEST_LIKE)), busy_slots(frame) if slots else ())
    timers = recognize(COUNTDOWN)
    plausible = {value for value in read_counts(recognize) if value is not None}
    if exact and slots and settled.kind == RUNNING and view.busy_slots != settled.busy_slots:
        return view
    if any(value != (settled.count, settled.total) for value in plausible) or \
            contradicts(settled, view, [] if timers is None else countdowns(timers),
                        bool(_box_rows(recognize(HARVEST_ALL)))):
        return view
    return None


class Later:
    """Queue evidence on dig-page frames seen on the way back, after two reads agreed on ``settled`` (a View, EMPTY
    or RUNNING): the first frame that contradicts it (contradicts) gives ``view`` and ``frame``, saved at once
    (``saved``: the save succeeded), so that a way back that fails afterwards keeps it too. Called with ``(frame,
    recognize)`` of frames known to be the dig page, and with ``slots=False`` of frames on which nothing is recognised
    while the dig page is being left; a recognition that could not run is no evidence."""

    def __init__(self, rt, settled, exact=False):
        self.rt, self.settled, self.view, self.frame, self.saved = rt, settled, None, None, False
        self.exact = exact  # contradiction's ``exact``: after 再次挖掘

    def __call__(self, frame, recognize, slots=True):
        if self.frame is not None:
            return
        view = contradiction(self.settled, frame, recognize, slots, exact=self.exact)
        if view is not None:
            self.view, self.frame = view, frame
            self.saved = save_queue(self.rt, view, frame)


def dig_ready(frame, recognize) -> bool:
    """For a tap's ``check``: the dig page's own landmarks on that tap frame (the title is checked by tap_on_page)."""
    return actions._hit(recognize(QUEUE_HEADER)) and read_count(recognize) is not None


# ---- waiting ----

def stopped(rt) -> bool:
    """The run was stopped, also between the client publishing stop.request and the tasker stopping (rt.stopped
    reads only the tasker): nothing more is reported then, neither success nor failure."""
    from android.device import android_user_stop
    return rt.stopped or android_user_stop()


def _any(recognize, nodes) -> bool:
    for node in nodes:
        result = recognize(node)
        if result is None or actions._hit(result):
            return True
    return False


def layer_evidence(recognize) -> bool:
    """The 「恭喜获得」 layer's title or hint read on the frame (a check that could not run counts): over a page that
    still reads, too. No page is accepted and no tap sent on such a frame."""
    return _any(recognize, (LAYER_TITLE, LAYER_HINT))


HARVEST_CHOICE = ("确认收获", "再次挖掘")  # the choice after 一键收获 (tap_choice taps either, see CHOICE_FITTED)


def harvest_choice(recognize) -> bool:
    """A HARVEST_LIKE row holding 确认收获 or 再次挖掘 anywhere on the frame (a check that could not run counts)."""
    harvest = recognize(HARVEST_LIKE)
    if harvest is None:
        return True
    return any(word in re.sub(r"\s", "", text) for text, _box in _box_rows(harvest) for word in HARVEST_CHOICE)


def evidence(recognize, *, caption=False) -> bool:
    """Something positive on a frame that is therefore no mere transition: the reward layer (layer_evidence) or
    harvest-like text (确认收获, 再次挖掘, ...) on the whole frame or anything read in the 一键收获 caption's place;
    with ``caption`` (only while the dig page is being opened: a page still settling may show it before its counter
    reads) the dig page's own caption, read once in its place (harvest_button) and on the whole frame as nothing but
    its own row (own_row), is no evidence. A check that could not run counts as evidence. Without ``caption`` (the second
    read, the way back) the caption counts: an unsettled frame between two digging reads that shows it contradicts
    them."""
    if layer_evidence(recognize):
        return True
    harvest, buttons = recognize(HARVEST_LIKE), recognize(HARVEST_ALL)
    if harvest is None or buttons is None:
        return True
    rows, captions = _box_rows(harvest), _box_rows(buttons)
    if not caption or not (rows or captions):
        return bool(rows or captions)
    button = harvest_button(buttons)  # the caption once, in its place
    return button is None or not all(own_row(text, box, button) for text, box in rows)


def wait_until(rt, what, done, source=lambda s, f, r: False, transitional=lambda s, f, r: False,
               seconds=OPEN_WAIT, caption=False, veto=None, observe=None, fade=0):
    """Poll fresh frames until ``done(screen, frame, recognize)`` returns something other than None/False and return
    ``(value, screen, frame, recognize)``. Frames for which ``source`` holds (the state being left) are waited through
    up to ``seconds``; a frame on which nothing at all is recognised (pages.nothing_recognised), or that
    ``transitional`` takes, only within TRANSITION_ALLOWANCE and only without positive evidence on it (``evidence``:
    a reward layer, harvest-like text); any other frame, or the time running out, saves that frame and stops. None
    when the run stopped. Stricter than pages.wait_screen (kept for that): a transition is forgiven only briefly, not
    for the whole wait, and ``transitional`` names the unsettled dig page. ``observe(screen, frame, recognize)``, when
    given, sees every current frame first; ``veto(screen, frame, recognize)``, when given, stops on any current frame
    that is not ``done`` and for which it holds, whatever the frame is classified as (with that frame). ``fade``: a
    page or the HUD fading (pages.fading) is waited through within that many seconds of the start, without positive
    evidence on it, like a transition (none by default)."""
    start = time.monotonic()
    while not stopped(rt):
        screen, frame, recognize = pages.screen_now(rt)
        if frame is None:
            return None
        if rt._frame_still_valid(frame):
            if layer_evidence(recognize):  # neither the screen expected nor one being left, whatever reads beneath
                raise Stop(f"{what}时出现了奖励层", [frame])
            if harvest_choice(recognize):  # what may follow a harvest tap: never waited through
                raise Stop(f"{what}时出现了「确认收获」或「再次挖掘」", [frame])
            if observe is not None:
                observe(screen, frame, recognize)
            value = done(screen, frame, recognize)
            if value is not None and value is not False:
                return value, screen, frame, recognize
            if veto is not None and veto(screen, frame, recognize):
                raise Stop(f"{what}时挖掘队列和刚才读到的不一致", [frame])
            elapsed = time.monotonic() - start
            transition = elapsed <= TRANSITION_ALLOWANCE and (
                pages.nothing_recognised(screen, recognize) or transitional(screen, frame, recognize)) \
                and not evidence(recognize, caption=caption)
            faded = elapsed <= fade and pages.fading(screen, recognize) and not evidence(recognize, caption=caption)
            if not (transition or faded or source(screen, frame, recognize)):
                raise Stop(f"{what}时出现了不该出现的画面", [frame])
            if elapsed >= seconds:
                raise Stop(f"{what}超时", [frame])
        rt.pause(.4)
    return None


def _titled(title):
    return lambda s, f, r: pages.is_exactly(s, title)


def _unsettled_dig(screen, frame, recognize) -> bool:
    return dig_page(screen) and read_view(screen, frame, recognize) is None


def _dig_misread(screen, recognize) -> bool:
    """The dig page with its title not read as exactly 「美鸭梨挖掘」 on this frame (not read at all, or read as another
    title beside a particle) while its 「挖掘队列」 header reads: not settled yet, waited through, never decided on."""
    return (pages.unread_title(screen) or (screen is not None and screen.kind == "page" and not dig_page(screen))) \
        and actions._hit(recognize(QUEUE_HEADER))


# ---- the way in and out ----

def tap_duck(rt) -> bool:
    """The 美鸭梨 menu from the HUD by the shared strict duck tap (pages.tap_duck: the duck in the same place on both
    tap frames, no forbidden label near the whole duck, a quit dialog or any other screen on any frame stops with
    that frame, no second attempt), with this task's words checked around the whole duck on both frames too and no
    reward layer and no harvest choice read on either (layer_evidence, harvest_choice; LayerMismatch with that frame)."""
    return pages.tap_duck(rt, words=dig_word_near, check=lambda _screen, recognize: not (
        layer_evidence(recognize) or harvest_choice(recognize)))


# Where a known page's back arrow may lead: the dig page back to the menu (or straight to the HUD), the menu to the HUD.
LEADS_TO = {DIG: (MENU,), MENU: ()}


def to_hud(rt, what, *, any_page=False, watch=None) -> bool:
    """Back to the HUD one strict step at a time: the back arrow of 美鸭梨挖掘 (only with its queue header and counter
    on both tap frames) or 美鸭梨 (with ``any_page``, the start of a run: of any page), tapped once (the whole
    observed title, whitespace aside, on both tap frames; no second attempt; this task's words checked), each step
    waited out before the next. The quit dialog, a modal, an unknown screen, a tap frame that is not that page or a
    page that does not go stops with that frame. The very frame that shows a page gone decides the next step: after
    美鸭梨挖掘 it must be 美鸭梨 or the HUD, after 美鸭梨 the HUD (LEADS_TO), else it stops with that frame. Reaching
    the HUD after the last allowed step succeeds. ``watch(frame, recognize)``, when given, sees every dig-page frame
    on the way (the frame deciding the step, both tap frames, the frames waited through: Later).

    Not settled yet, never decided on: a refusing tap frame of the same page (whole title, no reward layer, no harvest
    choice) whose back arrow, or on the dig page whose queue header and counter, are not read is decided again within
    OPEN_WAIT (pages.until_settled; both tap frames still need everything); after the tap, a frame whose title or HUD
    row is not read (pages.half_read) and the dig page with its title flickered beside its header (_dig_misread) are
    waited through, and only the HUD or the page the arrow leads to ends the wait (any other page stops there).

    Kept instead of pages.to_hud(single=True), which is looser here: it backs out of any page at every step, takes
    no task words or page check on the back arrow, forgives a transition for the whole wait and does not look once
    more after its last back arrow (plan risk 83)."""
    def on_dig(frame_, recognize_):  # the tap frames: tap_on_page has checked the title
        if watch is not None:
            watch(frame_, recognize_)
        return dig_ready(frame_, recognize_)

    frame, carried, left_known = None, None, None
    for step in range(BACK_STEPS + 1):
        if carried is not None:  # the frame the wait returned: decided on itself, not on a later one
            (screen, frame, recognize), carried = carried, None
        else:
            screen, frame, recognize = pages.screen_now(rt)
            if frame is None:
                return False
            if not rt._frame_still_valid(frame):
                rt.pause(.4)
                continue
        if layer_evidence(recognize):  # a reward layer over the HUD or a page: neither is reached nor tapped
            raise Stop(f"{what}时出现了奖励层", [frame])
        if harvest_choice(recognize):  # what may follow a harvest tap: no back arrow under it, no HUD reached
            raise Stop(f"{what}时出现了「确认收获」或「再次挖掘」", [frame])
        if screen.kind == "hud":
            return True
        if left_known is not None and not any(pages.is_exactly(screen, name) for name in LEADS_TO[left_known]):
            raise Stop(f"{what}：点了返回箭头之后出现了不该出现的画面", [frame])
        if step == BACK_STEPS:
            break
        known = next((name for name in (DIG, MENU) if pages.is_exactly(screen, name)), None)
        if screen.kind != "page" or not (known or any_page):
            kind = "另一个页面" if screen.kind == "page" else pages.SCREEN_KINDS.get(screen.kind, screen.kind)
            raise Stop(f"{what}时画面不是能安全退回的页面（{screen.reason or kind}）", [frame])
        if known == DIG and watch is not None:
            watch(frame, recognize)
        title = screen.title  # as observed: the page is left by its whole title, which messages never quote
        place = f"「{known}」页面" if known else pages.LEAVING

        def unsettled(s, f, r, t=title, dig=known == DIG):
            # A tap frame of the same page (whole title) with no reward layer or harvest choice on it whose back
            # arrow, or (the dig page) queue header and counter, is not read yet: read again, never tapped on.
            return pages.is_exactly(s, t) and not layer_evidence(r) and not harvest_choice(r) \
                and not (dig and dig_ready(f, r))
        if not pages.until_settled(rt, lambda t=title, p=place, k=known: pages.tap_on_page(
                rt, t, actions.BACK_ARROW, retry=False, exact=True, place=p,
                accept=guarded(actions.BACK_ARROW, on_dig if k == DIG else None)), unsettled, OPEN_WAIT):
            return False

        def gone(s, f, r, t=title, then=LEADS_TO.get(known)):
            # The HUD, or the very page this back arrow leads to (LEADS_TO); a page observed at the start: any other
            # title. Any other page is not waited through (staying does not take it): it stops with that frame.
            if s.kind == "hud":
                return True
            if then is None:
                return s.kind == "page" and not pages.same_title(s.title, t)
            return any(pages.is_exactly(s, name) for name in then)

        def staying(s, f, r, t=title, dig=known == DIG):
            # The page still shown, a page or the HUD whose title or row is not read on this frame (pages.half_read),
            # or the dig page with its title flickered while its 「挖掘队列」 header reads (_dig_misread).
            return pages.is_exactly(s, t) or pages.half_read(s) or (dig and _dig_misread(s, r))

        def seen(s, f, r, dig=known == DIG):  # the dig page still shown, or nothing recognised yet: Later sees it
            if dig and watch is not None and (dig_page(s) or pages.nothing_recognised(s, r) or _dig_misread(s, r)):
                watch(f, r, slots=dig_page(s))
        left = wait_until(rt, f"{what}：点了返回箭头之后等{place}离开", gone, staying, observe=seen)
        if left is None:
            return False
        carried, left_known = left[1:], known
    raise Stop(f"{what}：退了 {BACK_STEPS} 步还没回到大世界", [frame])


def _entry_unsettled(screen, frame, recognize) -> bool:
    """A tap frame of the menu entry that is the menu (title exactly 美鸭梨) with no reward layer and no harvest choice
    on it and the entry 「美鸭梨挖掘」 not read (OCR flicker beside a particle): not settled yet, read again. Page 2 of
    the menu reads like this too: it stops when the wait runs out, nothing sent."""
    return pages.is_exactly(screen, MENU) and not layer_evidence(recognize) and not harvest_choice(recognize) \
        and not actions._hit(recognize(MENU_DIG))


def _opening(screen, frame, recognize) -> bool:
    """What the wait for the dig page takes for the whole wait: the menu (the page being left), and, without positive
    evidence on it (evidence with the page's own caption), the dig page whose queue does not read yet or a page whose
    title is not read on this frame (pages.unread_title)."""
    if pages.is_exactly(screen, MENU):
        return True
    return (_unsettled_dig(screen, frame, recognize) or pages.unread_title(screen)) \
        and not evidence(recognize, caption=True)


def open_page(rt):
    """HUD -> 美鸭梨 -> 美鸭梨挖掘; returns ``(view, frame)`` of the first settled dig-page frame, None when stopped.

    Frames that are not settled yet are waited through within each step's own wait, never decided on: the menu fading
    in (within pages.FADE_ALLOWANCE) or with its title (or the HUD with its row) not read; a menu tap frame without the
    entry read (_entry_unsettled, pages.until_settled within OPEN_WAIT; both tap frames still need it); the dig page
    whose queue or title does not read yet, without contrary evidence (_opening). Another screen, a reward layer, a
    harvest choice, two counters or a guard refusal still stop at once."""
    if not tap_duck(rt):
        return None
    if wait_until(rt, "打开美鸭梨菜单", _titled(MENU), lambda s, f, r: s.kind == "hud" or pages.half_read(s),
                  fade=pages.FADE_ALLOWANCE) is None:
        return None
    # The entry must be on the page shown (page 1); page 2 has no entry and is not swiped to: it stops, frame saved.
    if not pages.until_settled(rt, lambda: pages.tap_on_page(rt, MENU, MENU_DIG, retry=False, exact=True,
                                                             accept=guarded(MENU_DIG)), _entry_unsettled, OPEN_WAIT):
        return None
    found = wait_until(rt, "打开美鸭梨挖掘页面", read_view, _opening, caption=True,
                       veto=lambda s, f, r: dig_page(s) and counter_conflict(r))
    return None if found is None else (found[0], found[2])


def read_known(rt, what, settled=None, unknown=None, exact=False):
    """Fresh frames until the dig page reads its queue as something other than UNKNOWN (read_view): ``(view,
    frame)``. A frame of the page (title exactly 美鸭梨挖掘) whose queue reads UNKNOWN or does not read yet is not
    settled yet (OCR flicker beside a particle: a countdown, the counter or the caption not read): waited through
    within OPEN_WAIT, then the last UNKNOWN read (``unknown``: the one read before, ``(view, frame)``) decides, on the
    first frame of the page after the time ran out. With ``settled`` (the first of two reads, EMPTY or RUNNING), an
    UNKNOWN read that contradicts it (contradiction) decides at once, as before, and any other frame that contradicts
    it stops (veto); without it two counters on a frame stop (counter_conflict). A frame on which nothing is
    recognised is forgiven briefly (wait_until); a reward layer, a harvest choice or any other screen stops. None when
    the run stopped. ``exact`` (after 再次挖掘): both contradiction checks with contradiction's ``exact`` (busy slots
    other than a running ``settled``'s contradict it too: plan risk 382, Codex p8-spend-r4, 2)."""
    deadline = time.monotonic() + OPEN_WAIT
    last = [unknown]

    def done(screen, frame, recognize):
        if not dig_page(screen):
            return None
        view = read_view(screen, frame, recognize)
        if view is not None and (view.kind != UNKNOWN or (
                settled is not None and contradiction(settled, frame, recognize, exact=exact) is not None)):
            return view, frame
        if view is not None:
            last[0] = view, frame
        return last[0] if time.monotonic() >= deadline else None
    if settled is None:
        veto = lambda s, f, r: dig_page(s) and counter_conflict(r)  # noqa: E731
    else:
        veto = lambda s, f, r: contradiction(settled, f, r, slots=dig_page(s), exact=exact) is not None  # noqa: E731
    found = wait_until(rt, what, done, lambda s, f, r: dig_page(s), seconds=OPEN_WAIT + SETTLE_SECONDS,
                       caption=settled is None, veto=veto)
    return None if found is None else found[0]


def inspect(rt, first, slots=False):
    """``(view, frame)`` deciding the outcome: a first frame that reads UNKNOWN is read again (read_known, within
    OPEN_WAIT: the last UNKNOWN decides only when the time runs out); one that reads HARVEST decides at once; an
    empty or a running one must be read the same way again on a fresh frame at least SETTLE_SECONDS later, else that
    second frame decides (as UNKNOWN when it reads the other one of the two or another counter: a queue does not go
    from digging to empty, or change its count, in a second)."""
    if first[0].kind == UNKNOWN:
        first = read_known(rt, "再读一次挖掘队列", unknown=first)
        if first is None:
            return None
    if first[0].kind not in SETTLED:
        return first
    if not rt.pause(SETTLE_SECONDS):
        return None
    # A frame between the two reads (the dig page whose queue does not read yet or reads UNKNOWN, or one on which
    # nothing is recognised) is waited through only when nothing on it contradicts the first read (contradiction: a
    # counter, a countdown, a caption, harvest-like text that empty or digging would not show); an UNKNOWN read that
    # does decides as such, any other frame that does stops with that frame.
    found = read_known(rt, "再读一次挖掘队列", settled=first[0], exact=slots)
    if found is None:
        return None
    view = found[0]
    if view.kind in SETTLED and (view.kind, view.count, view.total) != (first[0].kind, first[0].count, first[0].total):
        view = replace(view, kind=UNKNOWN)
    elif slots and view.busy_slots != first[0].busy_slots:  # after 再次挖掘: the slots on both reads (again_tied)
        view = replace(view, kind=UNKNOWN)
    return view, found[1]


def attempt(rt, step):
    """``step()`` with this task's stops: a Stop (its frames), a tap frame that did not agree, a guard refusal or an
    unrecognised screen (the refusing frame when it carries one) is saved and reported; None after any of them, and
    nothing more is sent. The user message is the error's fixed text; a guard refusal's OCR'd label goes to the
    diagnostic only (pages.diagnostic_reason)."""
    from navigation.models import NavigationError
    try:
        return step()
    except (Stop, actions.ScreenUnrecognised, NavigationError) as error:  # PageMismatch, FrameMismatch, guard too
        frames = error.frames if isinstance(error, Stop) else [getattr(error, "frame", None)]
        for index, frame in enumerate(frame for frame in frames if frame is not None):
            rt.diagnostic(f"android_dig_stop_{index}", pages.diagnostic_reason(error), image=frame)
        fail(rt, str(error))
    return None


def save_queue(rt, view, frame) -> bool:
    """The frame of a queue read neither empty nor digging nor harvestable, for the survey; True only when saved."""
    reference = rt.diagnostic("android_dig_queue", f"认不出的挖掘队列：{view.describe()}", image=frame)
    return isinstance(reference, dict) and reference.get("image_status") == "saved"


# ---- the game account and the harvest record ----

def data_root():
    from android.paths import DATA_ROOT
    return DATA_ROOT


class PendingHarvest(claim_records.PendingRecord):
    """The harvest tap sent for one game account (``binding``: android.account.Binding) and not yet seen to have
    landed (PENDING_NAME, the key HARVEST_KEY; AGAIN_KEY for a 再次挖掘 sent once the choice is fitted;
    claim_records.PendingRecord)."""

    def __init__(self, root, binding):
        super().__init__(root, binding, PENDING_NAME, (HARVEST_KEY, AGAIN_KEY), PENDING_BROKEN)


def tell_account(rt):
    """The game account on the HUD (account.identify: separate fresh frames, nothing sent): its Binding, the
    account.Unidentified that says why it cannot be told (only the harvest needs it: the queue is still read and
    reported), or None when the run stopped."""
    from android import account
    try:
        return account.identify(rt)
    except account.Unidentified as error:
        return error


def sent_inputs():
    """claim_records.sent_inputs (here, so that the tests can count this task's inputs)."""
    return claim_records.sent_inputs()


def again_tied(before, after) -> bool:
    """Whether the queue read after 再次挖掘 (``after``) is this dispatch's (Codex p8-spend-r1, finding 2; the
    orchestrator 12-10: confirmed against this dispatch, the queue's state before and after, not against any queue):
    digging (RUNNING) with the same count of the same total as the harvested queue (``before``, read HARVEST on the
    harvest's frame) and the same slots not plain. A job started by hand meanwhile, or any other queue, is not."""
    return (before is not None and after is not None and before.kind == HARVEST and after.kind == RUNNING
            and before.count is not None and after.count == before.count and after.total == before.total
            and bool(after.busy_slots) and after.busy_slots == before.busy_slots)


def clear_landed(rt, told, again=False) -> None:
    """After a run that read the queue empty or digging again on two frames: a harvest recorded for the account told
    at the start has landed (or was done by hand), so its record is cleared; a 再次挖掘 recorded (AGAIN_KEY) only with
    ``again``: this run's 再次挖掘 tied to its queue (again_tied), or a run that harvested nothing reading the queue
    empty (no dig of that 再次挖掘 is going on). A digging queue alone never clears it (Codex p8-spend-r1, finding 2: a
    job started by hand would). Kept (the safe side: it only refuses) when the account was not told or the
    focus changed since; RecordError when the record cannot be read or written."""
    from android import account
    if isinstance(told, account.Binding) and told.valid(rt):
        pending = PendingHarvest(data_root(), told)
        if pending.path.exists():  # no record yet: nothing is written (not even its lock file)
            pending.clear(HARVEST_KEY)
            if again:
                pending.clear(AGAIN_KEY)


# ---- 一键收获 ----

def harvest_ready(rt, binding, expected=None):
    """``accept(screen, recognize)`` for the harvest tap, on each tap frame: the page titled exactly 美鸭梨挖掘, no
    reward layer read, the queue reading HARVEST by its whole evidence (classify: header, n of 4, the caption once in
    its place, nothing else harvest-like, no countdown) and the account told at the start still holding."""
    def accept(screen, recognize):
        if not dig_page(screen) or layer_evidence(recognize) or not binding.valid(rt):
            return False
        queue = read_queue(recognize)
        if queue is None or classify(*queue, ())[0] != HARVEST:
            return False
        # With 再次挖掘 to follow: the queue inspected before (count of total), not another (Codex p8-spend-r2, 5).
        return expected is None or tuple(queue[0]) == tuple(expected[:2])
    return accept


def harvest_point(_screen, recognize):
    """The icon's point (harvest_aim) of the caption HARVEST_ALL reads on this tap frame, None when not read once."""
    result = recognize(HARVEST_ALL)
    button = None if result is None else harvest_button(result)
    return None if button is None else harvest_aim(button)[0]


def harvest_guard(_screen, recognize) -> str | None:
    """The label that refuses the harvest tap on this tap frame, or None: a shared forbidden word (pages.FORBIDDEN)
    or a DIG_WORDS row (再次挖掘, 挖掘, 选择物资, 消耗, ...) within pages.FORBIDDEN_MARGIN of the whole button (the icon's
    square joined with the caption box: harvest_aim), the caption's own row excepted (own_row; DIG_WORDS lists 收获
    too). A check that could not run, or a caption not read once, refuses."""
    result = recognize(HARVEST_ALL)
    button = None if result is None else harvest_button(result)
    if button is None:
        return "检查不了要点的地方附近有没有危险按钮"
    _point, around = harvest_aim(button)
    word = pages._forbidden_near(recognize, around)
    if word:
        return word
    words = recognize(DIG_WORDS)
    if words is None:
        return "检查不了要点的地方附近有没有危险按钮"
    for text, box in _box_rows(words):
        if pages._within_margin(box, around) and not own_row(text, box, button):
            return text or "危险按钮"
    return None


def tap_harvest(rt, binding, expected=None) -> bool:
    """The one 一键收获 tap: pages.tap_on_layer at HARVEST_POINT, decided and confirmed on two fresh frames that both
    pass harvest_ready, with the point verified on each (harvest_point: within actions.CONFIRM_TOLERANCE of
    HARVEST_POINT and of each other; the tap goes to the confirming frame's) and harvest_guard on each instead of the
    bare point's forbidden-word check; the confirming frame's deadline (actions.CONFIRM_DEADLINE_S). LayerMismatch
    with the first tap frame that does not pass, GuardRefusal next to a danger word; nothing is ever sent twice.

    A refusing tap frame that is not settled yet (harvest_unsettled: the queue not read whole beside a particle) is
    decided again on fresh frames within OPEN_WAIT (pages.until_settled); both tap frames still need the whole HARVEST
    evidence. A frame reading the queue empty or digging, a countdown, a layer or anything else still stops at once."""
    return pages.until_settled(rt, lambda: pages.tap_on_layer(
        rt, "「美鸭梨挖掘」页面上可以一键收获的挖掘队列", harvest_ready(rt, binding, expected), HARVEST_POINT,
        guard=harvest_guard, locate=harvest_point,
        verify=None if expected is None else lambda frame: busy_slots(frame) == tuple(expected[2])),
        harvest_unsettled(rt, binding), OPEN_WAIT)


def harvest_unsettled(rt, binding):
    """``unsettled(screen, frame, recognize)`` for the harvest tap: the page titled exactly 美鸭梨挖掘, the account told
    at the start still holding, no reward layer, no harvest choice, no two counters (counter_conflict), no countdown
    row read at all, and the queue not read (read_view None: the counter flickered) or read UNKNOWN (e.g. the caption
    not read once): not settled yet. A queue read EMPTY or RUNNING (or HARVEST and refused for another reason) is no
    flicker: it stops."""
    def unsettled(screen, frame, recognize):
        if not dig_page(screen) or not binding.valid(rt) or layer_evidence(recognize) or harvest_choice(recognize) \
                or counter_conflict(recognize):
            return False
        timers = recognize(COUNTDOWN)
        if timers is None or _box_rows(timers):
            return False
        view = read_view(screen, frame, recognize)
        return view is None or view.kind == UNKNOWN
    return unsettled


def keep_after(rt) -> int:
    """The frames after the harvest tap, saved for the survey (AFTER_HARVEST_GAPS apart; nothing is recognised on them
    but the 「重复登录提醒」, which pages.screen_now stops on, and nothing is sent): how many were saved before the
    last one or a capture failed or the run stopped (the caller checks the stop)."""
    saved = 0
    for index, gap in enumerate(AFTER_HARVEST_GAPS):
        if gap and not rt.pause(gap):
            break
        _screen, frame, _recognize = pages.screen_now(rt)
        if frame is None:
            break
        reference = rt.diagnostic(f"android_dig_after_harvest_{index}", "点了「一键收获」之后的画面（还没见过，没有再点）",
                                  image=frame)
        saved += isinstance(reference, dict) and reference.get("image_status") == "saved"
    return saved


# ---- after 一键收获: the choice, 确认收获 or 再次挖掘, the reward layer, the queue read again ----
#
# Written from upstream's Gameplay.dig (agent/daily/gameplay.py): after the gather tap a modal offers 确认收获 and
# 再次挖掘 side by side (PC: 确认收获 left of 再次挖掘); with DigRepeat 再次挖掘 is clicked and the dig page follows at
# once; without it 确认收获 is clicked, a reward layer is skipped, and the dig page follows.
# Fitted on device slot 1 (2026-12-05 21:46-22:01, game 3.0.1; one harvest, 11 frames of the choice): the choice is a
# dialog titled 「挖掘产出」 ~[568,165,138,40] (four 「20小时」 tiles under it), 「确认收获」 ~[437,557,132,40] and
# 「再次挖掘」 ~[708,559,132,38] on one row; read_screen calls it "unknown" and the dig page's title beneath, dimmed, OCRs
# differently on every frame, so the dialog identifies itself (choice_buttons, the orchestrator's rule of 12-05 21:57)
# and the page beneath is not read. 确认收获 (tapped at 22:00 through the probe) led straight back to the dig page with
# the queue 「(0/4)」: no reward layer. settle_dig still takes the 「恭喜获得」 layer as a tolerated branch (closed as the
# mail claim closes it; never seen after a harvest). 再次挖掘 (the AndroidDigRepeat switch, off by default) spends the
# dig's materials: written from upstream's flow, guarded like the mail claim (two frames, the guard, the per-account
# record AGAIN_KEY before the one tap, no retry), never tapped on the device; what follows it has never been seen.
CHOICE_FITTED = True
GATHER_CONFIRM, DIG_AGAIN = "确认收获", "再次挖掘"
CHOICE_TITLE = "挖掘产出"
CHOICE_TITLE_BOX = (568, 165, 138, 40)  # device slot 1
CHOICE_CONFIRM_BOX = (437, 557, 132, 40)
CHOICE_AGAIN_BOX = (708, 559, 132, 38)
CHOICE_PLACE_TOLERANCE = 24  # every box edge within this of its place
# The dialog's wording is read on the frame above the UID row (y >= 699 bottom left): titles, buttons and any other
# dialog's wording a second dialog or button row would show.
CHOICE_READ = [0, 0, 1280, 690]
CHOICE_WORDING = "挖掘产出|确认|确定|取消|再次挖掘|收获"
CHOICE_ROW_DY = 40  # the two buttons' centres differ by less than this vertically (one row)
CHOICE_CLEAR = 100  # the other button's box at least this far from the tap point
CHOICE_WAIT = 5.0  # seconds after 一键收获 for the choice
AFTER_CHOICE_WAIT = 8.0  # seconds after the choice for the reward layer or the dig page
AFTER_LAYER_WAIT = 5.0  # seconds after closing the layer for the dig page
AGAIN_KEY = "dig_again"  # PendingHarvest's key for a 再次挖掘 sent and not yet seen to land (the queue digging)


def _squashed_rows(result) -> list:
    return [(re.sub(r"\s", "", text), box) for text, box in _box_rows(result)]


def _distance(point, box) -> float:
    x, y = point
    bx, by, bw, bh = box
    dx = max(bx - x, 0, x - (bx + bw - 1))
    dy = max(by - y, 0, y - (by + bh - 1))
    return (dx * dx + dy * dy) ** .5


def _at_place(box, place) -> bool:
    return all(abs(int(a) - int(b)) <= CHOICE_PLACE_TOLERANCE for a, b in zip(box, place))


def choice_buttons(screen, recognize):
    """``(confirm box, again box)`` of the harvest choice read on this frame, else None. The dialog identifies itself:
    the frame read as "unknown" (or as the page titled exactly 美鸭梨挖掘; never the HUD, the quit dialog, the
    重复登录提醒, a modal or another page); no reward layer; no shared forbidden word anywhere (pages.FORBIDDEN: a paid
    screen); and among the dialog wording read above the UID row (CHOICE_WORDING in CHOICE_READ) exactly three rows:
    「挖掘产出」 at CHOICE_TITLE_BOX, 「确认收获」 at CHOICE_CONFIRM_BOX and 「再次挖掘」 at CHOICE_AGAIN_BOX (every edge
    within CHOICE_PLACE_TOLERANCE), each read once; any other such row (取消, 确定, a second title or button, a row
    holding these with more text) refuses. The buttons' centres on one row (CHOICE_ROW_DY), each box at least
    CHOICE_CLEAR from the other's tap point. A check that could not run refuses. The page beneath is not read."""
    from android import actions, touch_point
    if screen is None or not (screen.kind == "unknown" or pages.is_exactly(screen, DIG)):
        return None
    if layer_evidence(recognize):
        return None
    forbidden = recognize(pages.FORBIDDEN)
    if forbidden is None or actions._hit(forbidden):
        return None
    wording = recognize(actions.EXPOSED_TEXT, {"roi": list(CHOICE_READ), "expected": CHOICE_WORDING})
    if wording is None:
        return None
    rows = actions._blocks(wording) if actions._hit(wording) else []
    places = {CHOICE_TITLE: CHOICE_TITLE_BOX, GATHER_CONFIRM: CHOICE_CONFIRM_BOX, DIG_AGAIN: CHOICE_AGAIN_BOX}
    found = {}
    for text, box in rows:
        if text not in places or text in found or not _at_place(box, places[text]):
            return None
        found[text] = box
    if len(found) != 3:
        return None
    confirm, again = found[GATHER_CONFIRM], found[DIG_AGAIN]
    (cx, cy), (ax, ay) = touch_point(confirm), touch_point(again)
    if abs(cy - ay) >= CHOICE_ROW_DY or _distance((cx, cy), again) < CHOICE_CLEAR \
            or _distance((ax, ay), confirm) < CHOICE_CLEAR:
        return None
    return confirm, again


def again_committable(screen, recognize) -> bool:
    """The 「挖掘产出」 choice on a 再次挖掘 tap frame, recognised positively (Codex p8-spend-r1, finding 1; the
    orchestrator 12-10): read_screen's exact actions.UNRECOGNISED reason (every check ran: no duplicate-login screen,
    no quit dialog or its 取消, no close mark, no duck or back arrow; the choice's four saved frames of 12-05 read so),
    the 「重复登录提醒」 check run and negative, the shared ✕ template run and not matched, choice_buttons, and on the whole
    frame's rows (realm.frame_rows, read and not empty) no offer word (realm.TRIAL_OFFER: 补充, 恢复, 钻石, 水晶, 花露,
    使用, 获取, 开通, 充值, 购买, 不足, 不够), no shared forbidden word (pages.FORBIDDEN_WORDS) and no REALM_DANGER row but 「确认收获」 at its place (the saved frames read
    only the title, the weight, the counts, the four 「20小时」 and the two buttons). A check that could not run: no."""
    from android import realm
    if screen is None or screen.kind != "unknown" or screen.reason != actions.UNRECOGNISED:
        return False
    if actions.duplicate_login(recognize) is not False:
        return False
    # read_screen gives the same reason when the duck and the back arrow both match (Codex p8-spend-r2, 2): each of
    # its landmarks must have run and matched nothing.
    for node in (actions.QUIT_TITLE, actions.QUIT_CANCEL, actions.HUD_DUCK, actions.BACK_ARROW):
        found = recognize(node)
        if found is None or actions._hit(found):
            return False
    if not realm.close_marks_only_at(recognize, None) or choice_buttons(screen, recognize) is None \
            or not realm.regions_read(recognize, DIG_AGAIN):
        return False
    rows = realm.frame_rows(recognize)
    if not rows:
        return False
    for text, box, every in rows:
        # The shared forbidden words too, on the rows already read (Codex p8-spend-r3, 1).
        if realm.TRIAL_OFFER.search(text) or re.search(pages.FORBIDDEN_WORDS, text):
            return False
        if realm.REALM_DANGER.search(text) and not (text == GATHER_CONFIRM and all(
                _at_place(found, CHOICE_CONFIRM_BOX) for found in every)):
            return False
    return True


def choice_guard(index):
    """tap_on_layer's ``guard`` for the choice button ``index`` (0: 确认收获, 1: 再次挖掘): a shared forbidden word, or a
    DIG_WORDS row (消耗, 小时, 选择物资, the other button, ...) within pages.FORBIDDEN_MARGIN of the button's box, the
    button's own row excepted (the same text, every edge within OWN_ROW_EDGE). A check that could not run refuses."""
    label = (GATHER_CONFIRM, DIG_AGAIN)[index]

    def guard(screen, recognize):
        buttons = choice_buttons(screen, recognize)
        if buttons is None:
            return "检查不了要点的地方附近有没有危险按钮"
        box = buttons[index]
        word = pages._forbidden_near(recognize, box)
        if word:
            return word
        words = recognize(DIG_WORDS)
        if words is None:
            return "检查不了要点的地方附近有没有危险按钮"
        for text, found in _squashed_rows(words):
            own = text == label and all(abs(a - b) <= OWN_ROW_EDGE for a, b in zip(found, box))
            if pages._within_margin(found, box) and not own:
                return text or "危险按钮"
        return None
    return guard


def choice_partial(screen, recognize) -> bool:
    """The harvest choice not read whole on this frame yet (drawing in, or a row flickering beside a particle): an
    unknown screen, no reward layer, no shared forbidden word anywhere, and among the dialog wording read above the
    UID row (CHOICE_WORDING in CHOICE_READ) at least one row, every one of them 「挖掘产出」, 「确认收获」 or 「再次挖掘」
    at its own place (choice_buttons' places). Any other such row (取消, 确定, a merged row, a row out of place) is
    another dialog: no. A check that could not run: no. Waited through, never tapped on."""
    if screen is None or screen.kind != "unknown" or layer_evidence(recognize):
        return False
    forbidden = recognize(pages.FORBIDDEN)
    if forbidden is None or actions._hit(forbidden):
        return False
    wording = recognize(actions.EXPOSED_TEXT, {"roi": list(CHOICE_READ), "expected": CHOICE_WORDING})
    if wording is None:
        return False
    rows = actions._blocks(wording) if actions._hit(wording) else []
    places = {CHOICE_TITLE: CHOICE_TITLE_BOX, GATHER_CONFIRM: CHOICE_CONFIRM_BOX, DIG_AGAIN: CHOICE_AGAIN_BOX}
    return bool(rows) and all(text in places and _at_place(box, places[text]) for text, box in rows)


def wait_choice(rt):
    """After 一键收获: fresh frames until one reads the choice (choice_buttons). The dig page (the state being left),
    the choice not read whole yet (choice_partial) and frames on which nothing is recognised are waited through within
    CHOICE_WAIT; a reward layer or anything else stops at once with that frame, and so does the time running out."""
    start = time.monotonic()
    while not stopped(rt):
        requested = time.monotonic()
        screen, frame, recognize = pages.screen_now(rt)
        if frame is None:
            return None
        if requested - start >= CHOICE_WAIT:
            raise Stop("点了「一键收获」之后没有出现「确认收获」和「再次挖掘」的选择（超时）", [frame])
        if rt._frame_still_valid(frame):
            if choice_buttons(screen, recognize) is not None:
                return frame
            if layer_evidence(recognize):
                raise Stop("点了「一键收获」之后直接出现了奖励层（手机上还没见过）", [frame])
            if not (dig_page(screen) or choice_partial(screen, recognize)
                    or pages.nothing_recognised(screen, recognize)):
                raise Stop("点了「一键收获」之后出现了不该出现的画面（手机上还没见过）", [frame])
        rt.pause(.3)
    return None


def tap_choice(rt, told, index) -> bool:
    """One tap on the choice button ``index`` through pages.tap_on_layer: decided and confirmed on two fresh frames
    that both read the choice (choice_buttons) with the account told at the start still holding, the point taken
    from each frame within actions.CONFIRM_TOLERANCE, choice_guard on each; never sent twice.

    确认收获 (index 0) only: a first look or a refusing tap frame on which the choice is not read whole yet
    (choice_partial, the account still holding) is read again on fresh frames within OPEN_WAIT (pages.until_settled);
    both tap frames still need the whole choice. 再次挖掘 (index 1) spends the dig's materials: exactly as strict as
    before, one first look and one tap_on_layer, no frame read again."""
    from android import touch_point

    def locate(screen, recognize):
        buttons = choice_buttons(screen, recognize)
        if buttons is None or not told.valid(rt) or (index and not again_committable(screen, recognize)):
            return None  # 再次挖掘 (it spends): the choice recognised positively on both tap frames
        return touch_point(buttons[index])

    def unsettled(screen, _frame, recognize):
        return index == 0 and choice_partial(screen, recognize) and told.valid(rt)
    deadline = time.monotonic() + OPEN_WAIT
    while True:
        screen, frame, recognize = pages.screen_now(rt)
        if frame is None:
            return False
        point = locate(screen, recognize)
        if point is not None:
            break
        if not (unsettled(screen, frame, recognize) and time.monotonic() < deadline):
            raise Stop("挖掘收获的选择没有停稳，没有点", [frame])
        if stopped(rt) or not rt.pause(pages.SETTLE_STEP):
            return False
    label = (GATHER_CONFIRM, DIG_AGAIN)[index]

    def tap():
        return pages.tap_on_layer(rt, f"挖掘收获的选择（「{label}」）", lambda s, r: locate(s, r) is not None, point,
                                  guard=choice_guard(index), locate=locate)
    if index:
        return tap()
    return pages.until_settled(rt, tap, unsettled, OPEN_WAIT)


def settle_dig(rt, what, *, layer_ok=False, seconds=AFTER_CHOICE_WAIT, slots=False):
    """Fresh frames until the dig page reads a queue (read_view), then that queue read again (inspect): ``(view,
    frame)``, or ``("layer", frame)`` with ``layer_ok`` when the 「恭喜获得」 layer shows first (mailbox.is_claim_layer).
    The choice (whole or not read whole yet: choice_partial), the dig page whose queue does not read yet, frames with
    nothing recognised and, after the layer was closed (no ``layer_ok``), the layer leaving (any frame with its texts)
    are waited through; a frame with the layer's texts or a harvest choice on it is never read as the dig page.
    Anything else stops with that frame."""
    from android import mailbox
    start = time.monotonic()
    while not stopped(rt):
        requested = time.monotonic()
        screen, frame, recognize = pages.screen_now(rt)
        if frame is None:
            return None
        if requested - start >= seconds:
            raise Stop(f"{what}之后画面没有停在预期的地方（超时）", [frame])
        if rt._frame_still_valid(frame):
            if layer_ok and mailbox.is_claim_layer(screen, recognize):
                return "layer", frame
            view = None if layer_evidence(recognize) or harvest_choice(recognize) \
                else read_view(screen, frame, recognize)
            if view is not None:
                return inspect(rt, (view, frame), slots=slots)
            waited = choice_buttons(screen, recognize) is not None or choice_partial(screen, recognize) \
                or pages.nothing_recognised(screen, recognize) or _unsettled_dig(screen, frame, recognize) \
                or (not layer_ok and (mailbox.is_claim_layer(screen, recognize) or layer_evidence(recognize)))
            if not waited:
                raise Stop(f"{what}之后出现了不该出现的画面（手机上还没见过）", [frame])
        rt.pause(.3)
    return None


def close_layer(rt, told) -> bool:
    """The 「恭喜获得」 layer after 确认收获, closed with one tap at redeem.DISMISS_POINT as the mail claim closes it
    (two tap frames showing the layer, nothing read around the point, its pixels plain, no input strip, the account
    still holding; never sent twice). A refusing tap frame that is an unknown screen with the layer's texts (some of
    them) read but not the whole layer (mailbox.is_claim_layer: drawing in, or a text flickering), the account still
    holding, is read again on fresh frames within OPEN_WAIT (pages.until_settled); a layer with something at the
    point, or any other screen, still stops at once."""
    from android import mailbox, redeem

    def accept(screen, recognize):
        return mailbox.is_claim_layer(screen, recognize) and mailbox.blank_at_point(recognize) and told.valid(rt)

    def unsettled(screen, _frame, recognize):
        return screen.kind == "unknown" and layer_evidence(recognize) and not mailbox.is_claim_layer(screen, recognize) \
            and told.valid(rt)
    return pages.until_settled(rt, lambda: pages.tap_on_layer(
        rt, "挖掘收获后的「恭喜获得」奖励层", accept, redeem.DISMISS_POINT,
        verify=lambda frame: not redeem.strip_open(frame) and mailbox.point_plain(frame)), unsettled, OPEN_WAIT)


def finish_harvest(rt, told, repeat):
    """After 一键收获 was sent: the choice, the chosen tap, the layer (确认收获 only), the dig page read again on two
    frames. ``(view, frame)`` of that read, or None when the run stopped; Stop on the first screen that does not read
    as expected. With ``repeat`` (the switch on) 再次挖掘 is tapped once, its record (AGAIN_KEY) written before the tap
    and taken back only when the input count proves nothing went down; never tried again."""
    if wait_choice(rt) is None or stopped(rt):
        return None
    if not repeat:
        if not tap_choice(rt, told, 0) or stopped(rt):
            return None
        first = settle_dig(rt, "点了「确认收获」", layer_ok=True)
        if first is None or stopped(rt):
            return None
        if first[0] != "layer":
            return first
        if not close_layer(rt, told) or stopped(rt):
            return None
        return settle_dig(rt, "关掉奖励层", seconds=AFTER_LAYER_WAIT)
    pending = PendingHarvest(data_root(), told)
    if AGAIN_KEY in pending.keys():
        raise Stop("之前点过一次「再次挖掘」，之后没有看到挖掘队列重新开始；为免重复，这次没有再点", [])
    pending.mark(AGAIN_KEY)  # before the tap: a record that cannot be written sends nothing
    from android import realm
    before = sent_inputs()
    try:
        sent = tap_choice(rt, told, 1)
    except BaseException:
        after_count = sent_inputs()
        claim_records.take_back_if_unsent(before, after_count, lambda: pending.clear(AGAIN_KEY))
        if not realm.provably_unsent(before, after_count):  # it may have gone out: no later task starts
            realm.end_run(rt)
        raise
    if not sent:
        after_count = sent_inputs()
        claim_records.take_back_if_unsent(before, after_count, lambda: pending.clear(AGAIN_KEY))
        if not realm.provably_unsent(before, after_count):
            realm.end_run(rt)
        return None
    # After the sent 再次挖掘 anything but a settled queue ends the whole run, not only this task (Codex
    # p8-spend-r2, 4: the next task would tap the dig page's back arrow from wherever this one stopped).
    try:
        after = None if stopped(rt) else settle_dig(rt, "点了「再次挖掘」", slots=True)
    except BaseException:
        realm.end_run(rt)
        raise
    if after is None or after[0].kind not in SETTLED:
        realm.end_run(rt)
    return after


def harvest(rt, frame, told, view=None):
    """The queue read HARVEST on ``frame``: one 一键收获 tap for the account ``told`` at the start, then stop (False);
    once the choice is fitted (CHOICE_FITTED), finish_harvest after it: ``(how, (view, frame))`` with ``how``
    "confirm" or "again" and the dig page's queue read again, or False.

    Refused, with nothing sent (the frame saved, the way back, the reason reported): an account that could not be
    told (its frames saved too), a focus change since it was told, a record that cannot be read, or a harvest already
    recorded for it and not seen to land since. Otherwise the record (PendingHarvest, HARVEST_KEY) is written before
    the tap (RecordError: refused, nothing sent), taken back only when the input count proves nothing went down
    (claim_records.take_back_if_unsent), and kept after a sent tap until a later run reads the queue empty or digging.

    With CHOICE_FITTED (device slot 1's frames) finish_harvest follows; unfitted, the task saves the next frames
    (keep_after) and stops there by design, unfinished, without going back."""
    from android import account
    if isinstance(told, account.Unidentified):
        return refuse(rt, f"{account.refusal(told)}，不知道是哪个账号的收获记录，没有点「一键收获」", [frame, *told.frames])
    if not told.valid(rt):
        return refuse(rt, "开始时认出游戏账号之后焦点变过，没法确认还是同一个账号，没有点「一键收获」", [frame])
    try:
        pending = PendingHarvest(data_root(), told)
        if HARVEST_KEY in pending.keys():
            return refuse(rt, "之前点过一次「一键收获」，之后没有看到挖掘队列变空或重新开始挖掘；为免重复，这次没有再点。"
                              "如果其实没有收获，请在游戏里手动收获一次，之后会自动恢复", [frame])
        pending.mark(HARVEST_KEY)  # before the tap: a record that cannot be written sends nothing
    except RecordError as error:
        return refuse(rt, str(error), [frame])

    from android import options
    repeat = CHOICE_FITTED and options.switch_on(rt, options.DIG_REPEAT)
    # With 再次挖掘 to follow, the harvest tap frames must read the queue inspected (its count, total and slots), so
    # that the repeat and its check (again_tied) are about the same queue (Codex p8-spend-r2, 5).
    expected = (view.count, view.total, view.busy_slots) if repeat and view is not None else None

    def tap():
        before = sent_inputs()
        try:
            sent = tap_harvest(rt, told, expected)
        except BaseException:  # a mismatch, a guard refusal, a stop, a device error: kept unless provably unsent
            claim_records.take_back_if_unsent(before, sent_inputs(), lambda: pending.clear(HARVEST_KEY))
            raise
        if not sent:  # the run stopped: before or after the send
            claim_records.take_back_if_unsent(before, sent_inputs(), lambda: pending.clear(HARVEST_KEY))
        return sent
    if not attempt(rt, tap) or stopped(rt):
        return False
    if CHOICE_FITTED:
        after = attempt(rt, lambda: finish_harvest(rt, told, repeat))
        if not after or stopped(rt):
            return False
        return ("again" if repeat else "confirm"), after
    saved = attempt(rt, lambda: keep_after(rt))
    if stopped(rt):
        return False
    rt.log("美鸭梨挖掘：已点了一次「一键收获」。之后的画面在安卓上还没见过，这一版点完就停下，不点「确认收获」「再次挖掘」"
           f"或别的按钮，也不返回；{'之后的画面已保存' if saved else '之后的画面没能保存'}。请在游戏里把收获做完。本项未完成。")
    return False


def refuse(rt, reason, frames) -> bool:
    """A harvest refused with nothing sent: ``frames`` saved, the way back to the HUD, then ``reason`` reported."""
    for index, frame in enumerate(frame for frame in frames if frame is not None):
        rt.diagnostic(f"android_dig_harvest_refused_{index}", reason, image=frame)
    back = attempt(rt, lambda: to_hud(rt, "返回大世界"))
    if back is None or stopped(rt):
        return False
    if not back:
        return fail(rt, "没能回到大世界")
    return fail(rt, reason)


# ---- the task ----

def run(rt) -> bool:
    told = []

    def look():
        if not to_hud(rt, "开始前回到大世界", any_page=True):
            return None
        account_ = tell_account(rt)
        if account_ is None or stopped(rt):
            return None
        told.append(account_)
        first = open_page(rt)
        return first and inspect(rt, first)
    seen = attempt(rt, look)
    # The way back only after the page was read: after a stop, a guard refusal or a fatal error nothing more is sent.
    if not seen or stopped(rt):
        return False
    view, frame = seen
    harvested = None
    if view.kind == HARVEST:
        before = view
        result = harvest(rt, frame, told[0], view)
        if not result or stopped(rt):
            return False
        harvested, (view, frame) = result
        if view.kind not in SETTLED:  # plan risk 302: after the harvest only an empty or a digging queue goes back
            saved = save_queue(rt, view, frame)
            return fail(rt, f"收获之后认不出挖掘队列的状态（{view.summary()}），停在挖掘页上没有再点，请在游戏里看一下；"
                            f"{'画面已保存' if saved else '画面没能保存'}")
        if harvested == "again" and view.kind == RUNNING and not again_tied(before, view):
            # A digging queue that is not the harvested one's (Codex p8-spend-r1, finding 2): the record is kept, the
            # task stops on the dig page with the frame saved and reports what it read.
            saved = save_queue(rt, view, frame)
            from android import realm
            try:
                return fail(rt, f"点了「再次挖掘」之后读到正在挖的队列（{view.summary()}），和收获前的队列（{before.summary()}）"
                                f"对不上，没法确认是这次重新开始的挖掘；「再次挖掘」的记录留着，停在挖掘页上没有再点，请在游戏里看一下；"
                                f"{'画面已保存' if saved else '画面没能保存'}")
            finally:  # the run ends on the dig page (Codex p8-spend-r2, 4), after the report, whatever it raised (r3, 3)
                realm.end_run(rt)
    # Saved before anything else is sent: a queue neither empty nor digging, never seen yet, for the survey.
    saved = False if view.kind in SETTLED else save_queue(rt, view, frame)
    later = Later(rt, view, exact=harvested == "again") if view.kind in SETTLED else None
    try:
        back = attempt(rt, lambda: to_hud(rt, "返回大世界", watch=later))
    except BaseException:
        if harvested == "again":  # plan risk 381: after 再次挖掘 a way back that raised ends the whole run
            from android import realm
            realm.end_run(rt)
        raise
    if harvested == "again" and not back:  # plan risk 381 (Codex p8-spend-r4, 1): failed or stopped on the way back
        from android import realm
        realm.end_run(rt)
    # A stop (also one only requested so far) reports nothing: neither the outcome nor a failure.
    if back is None or stopped(rt):
        return False
    if not back:
        return fail(rt, "没能回到大世界")
    if later is not None and later.frame is not None:  # the way back saw a queue that contradicts the reads
        view, saved = replace(later.view, kind=UNKNOWN), later.saved  # saved when it was seen
    if stopped(rt):
        return False
    if view.kind in SETTLED:
        try:
            clear_landed(rt, told[0], again=(harvested == "again" and view.kind == RUNNING)
                         or (harvested is None and view.kind == EMPTY))
        except RecordError as error:
            return fail(rt, str(error))
        if stopped(rt):  # a stop requested meanwhile reports nothing
            return False
    done = {"confirm": "收获了挖掘（点了「一键收获」和「确认收获」）。", "again": "收获并再次挖掘了（点了「一键收获」和「再次挖掘」）。",
            None: ""}[harvested]
    if view.kind == EMPTY:
        if harvested == "again":  # 再次挖掘 that left the queue empty did not land (its record is kept)
            return fail(rt, "点了「再次挖掘」之后挖掘队列是空的，没有看到重新开始挖掘")
        rt.log(f"美鸭梨挖掘：{done}挖掘队列现在是空的。" if harvested else "美鸭梨挖掘：没有可收获的挖掘。")
        return True
    if view.kind == RUNNING:
        rt.log(f"美鸭梨挖掘：{done}挖掘队列还在进行（队列 {view.count}/{view.total}），约 {clock(view.left)} 后挖完。")
        return True
    rt.log(f"美鸭梨挖掘：认不出挖掘队列的状态（{view.summary()}）。这一版只认得空的、正在挖的和挖完待收获的队列，"
           f"没有点队列里的任何按钮，请在游戏里看一下；{'画面已保存' if saved else '画面没能保存'}。本项未完成。")
    return False


def fail(rt, reason) -> bool:
    from android.device import android_user_stop
    if not rt.stopped and not android_user_stop():  # a user stop is no failure
        rt.log(f"美鸭梨挖掘：{reason}，本项未完成。")
    return False
