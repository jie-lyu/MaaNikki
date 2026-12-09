"""幻境挑战 on the Android client (MaaNikki_Android_Realm): 活跃能量 spent on 祝福闪光幻境's quick challenge, the plain
fallback of upstream's realm queue (agent/action/realm_queue.py, agent/daily/gameplay.py Gameplay.realm with kind
"bless": the calendar's energy, the realm page, the level 福鸣之井, 困难, 快速挑战, Max, the dialog's commit).

HUD -> 奇想日历 (pages.tap_shortcut) -> the energy read on two settled frames -> the 幻境挑战 card (its label, under the
energy refill timer) -> the 幻境挑战 overview -> 祝福闪光幻境 -> the level already selected must be 「福鸣之井试炼」 (its
heading on the right panel) -> 困难 -> 快速挑战 -> the 「试炼奖励」 dialog, which identifies itself (trial_dialog) -> its
count, cost line and energy read on two frames -> with the switch AndroidRealmSpend off (the default): what a spend
would do is reported (how many times the energy allows, how much energy), then the dialog's 取消 and the back arrows of
祝福闪光幻境, 幻境挑战 and 奇想日历 to the HUD.

With the switch on (written from upstream's flow, never run on the device): the account told on the HUD at the start;
the dialog's count set to the maximum by one tap on the stepper's right end (>|, MAX_POINT); the count read again on
two frames must be what the energy allows (energy // cost per time) and the cost line must say so, else 取消 and back,
nothing spent; then the one committing tap 「注入活跃能量」, decided and confirmed on two frames that both identify the
dialog with that count (pages.tap_on_layer), guarded like the mail claim (no shared forbidden word and no REALM_DANGER
row within pages.FORBIDDEN_MARGIN of the button but its own row and the dialog's own cost line in place), the
per-account record (SpendRecord: one spend per account and game day) written before it, taken back only when the input
count proves nothing went down, no retry; then the next frames are saved and the task stops by design without going
back (what follows the commit has never been seen on the phone).

What the phone showed (game 3.0.1, frames of 2026-12-05 21:36 and 2026-12-06 00:30, 1280x720): 奇想日历 reads the
energy 「192/350」 at [602,97,102,25] (CALENDAR_ENERGY), the refill timer 「13:07:38后全部恢复」 at [601,191,204,27] and the
card label 「幻境挑战」 at [601,224,120,34] under it; the overview 幻境挑战 has 「祝福闪光幻境」 at [248,519,134,31]; the
祝福闪光幻境 page has the selected level's heading 「福鸣之井试炼」 at [684,139,200,38] (the list shows it at
[161,203,119,24]), 简单/普通/困难 at [724|878|1032,347], 「收取奖励消耗：40」 at [805,603,196,27] and 快速挑战 at
[706,648,129,34] (a 「挑战」 button right of it at [997,643,72,41]: never tapped). 快速挑战 opened 「试炼奖励」 (TRIAL_ROWS):
「注入活跃能量换取试炼奖励」, 「换取次数」 with the stepper |< − 1 + >| (the count 「1」 at [632,342,13,20], 「+」 at
[732,338,33,29], 「>|」 read once as 「H」 at [783,337,31,27], matched by its pixels (TRIAL_MAX); |< and − never read), 「消耗40活跃能量，领取奖励1次」, the energy
「227/350+」 at [844,92,149,33], 「今日剩余高倍次数：3/3」 at [536,97,238,24], 「取消」 at [446,483,72,41] and the commit
button 「注入活跃能量」 at [697,483,188,37] with a 「2倍」 badge at [896,454,49,32]. 快速挑战 spent nothing (227 before,
228 after 取消: the refill); 取消 led back to 祝福闪光幻境. read_screen calls the dialog "unknown" (its 取消 hits
QUIT_CANCEL without the quit title): the dialog is the quit dialog only with the quit dialog's own title, here and in
read_screen. Never seen: the stepper's controls tapped (which one is the maximum is an inference: >| at the right end,
mirroring |<, where upstream's PC Max sits), the dialog with too little energy or no times left, anything after the
commit, a level other than 福鸣之井试炼 selected, the weekly realms and 无畏心芒试炼 (upstream's queue: not built).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import re
import time

from android import actions, claim_records, pages
from android.claim_records import RecordError

CALENDAR, HUB, BLESS = "奇想日历", "幻境挑战", "祝福闪光幻境"
TITLES = (CALENDAR, HUB, BLESS)
CALENDAR_ENERGY = "MaaNikki_Android_CalendarEnergy"
CALENDAR_CARD = "MaaNikki_Android_CalendarRealmCard"  # 「幻境挑战」 on 奇想日历
HUB_BLESS = "MaaNikki_Android_RealmBlessCard"  # 「祝福闪光幻境」 on 幻境挑战
BLESS_LEVEL = "MaaNikki_Android_BlessLevel"  # the selected level's heading 「福鸣之井试炼」
BLESS_HARD = "MaaNikki_Android_BlessHard"  # 「困难」
# 「困难」 selected (risk 314, device 12-06 17:28): the selected tab's tile is lit in a warm colour. In the tab's region
# [1012,316,92,90] the pixels of that colour (HSV 8-25, 70-210, 125-230) number 2,116-2,230 on the 28 saved 祝福闪光幻境 frames
# with 困难 selected and 961-1,151 on the 6 with 普通 selected (0 under the dialog's dim); the node asks for 1,700 and is read only on that page.
BLESS_HARD_SELECTED = "MaaNikki_Android_BlessHardSelected"
BLESS_QUICK = "MaaNikki_Android_BlessQuick"  # 「快速挑战」
TRIAL_COUNT = "MaaNikki_Android_TrialCount"  # the stepper's count
TRIAL_ENERGY = "MaaNikki_Android_TrialEnergy"  # 「227/350+」 in the dialog
TRIAL_MAX = "MaaNikki_Android_TrialMax"  # the stepper's >|, by its pixels (trial_max.png)
NODES = (CALENDAR_ENERGY, CALENDAR_CARD, HUB_BLESS, BLESS_LEVEL, BLESS_HARD, BLESS_HARD_SELECTED, BLESS_QUICK,
         TRIAL_COUNT, TRIAL_ENERGY, TRIAL_MAX)
LABELS = {CALENDAR_CARD: "幻境挑战", HUB_BLESS: "祝福闪光幻境", BLESS_HARD: "困难", BLESS_QUICK: "快速挑战"}
LEVEL = "福鸣之井试炼"
LEVEL_PLACE = (660, 125, 250, 65)  # BLESS_LEVEL's roi: where the selected level's heading reads (selected_level)
LEVEL_NAME = "福鸣之井"  # a heading holding it is this level read with a particle beside it, never another level
LEVEL_STOP = f"祝福闪光幻境上选中的不是「{LEVEL}」（选别的关卡还没做），没有点"
ENERGY_TEXT = re.compile(r"^(\d{1,4})[/／](\d{2,4})\+?$")
MIN_ENERGY = 40  # upstream Gameplay.MIN_ENERGY["bless"]

# Every row read on the frame minus the UID corner (x < 260, y > 660; the probe's ocr_rects): the part above it and the
# part right of it, a row read in both counted once (frame_rows).
UID_CORNER_X, UID_CORNER_Y = 260, 660
ROW_RECTS = ([0, 0, 1280, UID_CORNER_Y + 1], [UID_CORNER_X, 0, 1280 - UID_CORNER_X, 720])
# The guard on the realm pages (the probe's realm_check, fitted on device slots 1 and 2): what starts or commits
# something (挑战 anywhere: 开始挑战, a merged 「快速挑战 挑战」; a confirmation, a purchase or exchange, a spend, a sweep,
# 前往, and an energy shortage's offers: upstream confirm_unavailable reads 「(活跃)?能量(不足|不够)」).
REALM_DANGER = re.compile("挑战|确认|确定|注入|购买|兑换|消耗|扫荡|前往|领取|充值|立即|补充|恢复|钻石|水晶|花露|使用|获取|开通|不足|不够")
REALM_INERT = re.compile(r"^\d{1,2}:\d{2}:\d{2}后全部恢复$")  # the calendar's refill timer above the card: no control
DIALOG_BUTTON = re.compile("^(取消|确认|确定)$")
# 快速挑战's own cost label: exactly one such row, at its place relative to the label (device slot 1: [805,603,196,27]
# against [706,648,129,34]); anything else refuses as a danger row.
QUICK_COST = re.compile(r"^收取奖励消耗[：:]\d{1,3}$")
QUICK_COST_OFFSET, QUICK_COST_SIZE = (99, -45), (196, 27)
QUICK_COST_SLACK, QUICK_COST_SIZE_SLACK = 12, (40, 10)
# The 「试炼奖励」 dialog (device slot 2, three frames): each row read exactly once with every box within TRIAL_TOLERANCE
# of its place; no other row holding TRIAL_OTHER wording; 取消 and the commit on one row (TRIAL_ROW_DY), 取消's centre at
# least TRIAL_CLEAR from every box of the commit and of any 「N倍」 badge.
TRIAL_TITLE, TRIAL_LINE, TRIAL_CANCEL, TRIAL_COMMIT = "试炼奖励", "注入活跃能量换取试炼奖励", "取消", "注入活跃能量"
TRIAL_ROWS = {TRIAL_TITLE: (581, 163, 116, 35), TRIAL_LINE: (482, 225, 304, 28), TRIAL_CANCEL: (446, 483, 72, 41),
              TRIAL_COMMIT: (697, 483, 188, 37)}
TRIAL_TOLERANCE = 24
TRIAL_OTHER = re.compile("取消|确认|确定|注入|试炼奖励|提示|退出")
TRIAL_SHORT = re.compile("不足|不够")  # an energy shortage's wording (upstream confirm_unavailable): never trial_partial
TRIAL_BADGE = re.compile(r"^\d+倍$")
TRIAL_COST = re.compile(r"^消耗(\d{1,4})活跃能量[，,]领取奖励(\d{1,3})次$")
TRIAL_COST_PLACE = (496, 422, 293, 28)
TRIAL_TIMES = re.compile(r"^今日剩余高倍次数[：:](\d{1,2})[/／](\d{1,2})$")
TRIAL_TIMES_PLACE = (536, 97, 238, 24)  # the dialog's own (the page's shows at [884,28] beneath it): reported only
TRIAL_ROW_DY, TRIAL_CLEAR = 40, 100
# The commit's own checks on each tap frame (Codex p8-spend-r1, finding 1; the orchestrator 12-10: the dialog
# recognised positively, any stop screen, unknown layer mark or offer word a veto, an unreadable check a refusal):
# - TRIAL_OFFER: an energy shortage's or a purchase's wording anywhere on the frame (the page beneath reads none of it
#   on the saved dialog frames: its rows are the level list, 困难, 挑战, 快速挑战 and its cost label);
# - TRIAL_PANEL: the dialog's panel (x, y, w, h); a REALM_DANGER row inside it other than the dialog's own rows (its
#   line, the commit, the cost line in place) refuses (the saved frames read inside it only the energy, the times left,
#   the title, the line, 换取次数, the stepper, the cost line, the 2倍 badge, 取消 and the commit);
# - TRIAL_MODAL_CLOSE: where the shared ✕ template (actions.MODAL_CLOSE) matches on the dialog's saved frames; a match
#   anywhere else is another layer's close mark.
TRIAL_OFFER = re.compile("补充|恢复|钻石|水晶|花露|使用|获取|开通|充值|购买|不足|不够")
TRIAL_PANEL = (420, 80, 580, 460)
TRIAL_MODAL_CLOSE, TRIAL_MODAL_SLACK = (962, 161, 36, 36), 8  # the dialog's frames of 12-06 00:31 and 00:36: all three
# The stepper's >| (OCR read it once, as 「H」): TRIAL_MAX matches its pixels (trial_max.png, cut from slot 2's frame at
# MAX_BOX) at 1.0 on all eight saved dialog frames and at most 0.47 on the 1,499 other saved frames (threshold 0.9);
# its box within MAX_SLACK of MAX_BOX is the evidence that the control is where it was (OCR reads its neighbour 「+」
# as 「十」 or merged with >| on a composed frame, so the 「+」 is no evidence). MAX_POINT, the box's centre, is the
# maximum by inference, never tapped on the device.
# The 「祝福闪光数量溢出」 dialog the game shows after 注入活跃能量 when the 祝福闪光 are over capacity (device 12-10 00:46,
# three frames, all alike: nothing injected, the energy unchanged; it asks 「是否前往消耗？」 and its 确认 leads to spending
# 祝福闪光, never tapped). It identifies itself (overflow_dialog): each OVERFLOW_ROWS row exactly once at its place
# (OVERFLOW_TOLERANCE), 取消 and 确认 on one row, the tap (取消's centre) at least TRIAL_CLEAR from every box of 确认; no
# other dialog wording (OVERFLOW_OTHER) anywhere, no offer or forbidden word anywhere, no REALM_DANGER row inside
# OVERFLOW_PANEL but its own question and 确认 (the page beneath reads 快速挑战, 挑战 and 收取奖励消耗 outside the panel);
# its own close mark only at OVERFLOW_CLOSE, never tapped.
OVERFLOW_TITLE, OVERFLOW_CANCEL, OVERFLOW_CONFIRM = "祝福闪光数量溢出", "取消", "确认"
OVERFLOW_CAPACITY = re.compile(r"^容量[：:]\s*(\d{1,5})[/／](\d{1,5})$")
OVERFLOW_QUESTION = re.compile(r"^是否前往消耗[?？]$")
OVERFLOW_ROWS = ((OVERFLOW_TITLE, (527, 180, 222, 30)), (OVERFLOW_CAPACITY, (540, 325, 199, 29)),
                 (OVERFLOW_QUESTION, (549, 356, 167, 29)), (OVERFLOW_CANCEL, (460, 461, 72, 41)),
                 (OVERFLOW_CONFIRM, (745, 461, 72, 41)))
OVERFLOW_TOLERANCE = 24
OVERFLOW_OTHER = re.compile("取消|确认|确定|注入|试炼奖励|提示|退出|溢出")
OVERFLOW_PANEL = (300, 165, 670, 390)
OVERFLOW_CLOSE = (929, 177, 36, 36)
# The page's own energy at the top right (「223/350+」: [1119,27,113,26] on the page, [1090,26,142,27] under the
# overflow dialog): exactly one ENERGY_TEXT row centred inside PAGE_ENERGY_AREA; read after the overflow is left, to
# prove nothing was injected before the record is taken back.
PAGE_ENERGY_AREA = (1040, 10, 240, 50)
MAX_BOX, MAX_SLACK = (781, 335, 36, 31), 6
MAX_POINT = (798, 350)
OPEN_WAIT, SETTLE_GAP = 6.0, 1.0
AFTER_COMMIT_GAPS = (0, 1.5, 1.5)
SPEND_KEY = "bless"
# No commit within SPEND_MARGIN of the game's daily reset (account_state.game_day, 04:00 at UTC+8): the record is kept
# per game day, and a record marked before the reset and a tap sent after it would let the next day's run spend again
# that same game day (Codex p8-unit2-r1, 1). The tap goes out within seconds of the record (one tap_on_layer).
SPEND_MARGIN = timedelta(minutes=10)
PENDING_NAME = "realm_pending.json"
PENDING_BROKEN = ("幻境的安卓注入记录（数据目录里的 config/android/accounts/<账号>/realm_pending.json）读不出或写不进去；"
                  "确认游戏里今天的活跃能量用掉没有之后，删掉这个文件就会重置")
NAME = "幻境（祝福闪光）"


class Stop(Exception):
    """The task stops here with ``frames`` saved and nothing more sent (no way back either)."""

    def __init__(self, reason, frames=()):
        super().__init__(reason)
        self.frames = [frame for frame in frames if frame is not None]


# ---- reading ----

def _same_block(a, b) -> bool:
    width = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    height = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    return width > 0 and height > 0 and width * height >= .5 * min(a[2] * a[3], b[2] * b[3])


def in_uid_corner(box) -> bool:
    return box[0] < UID_CORNER_X and box[1] + box[3] > UID_CORNER_Y + 1


def frame_rows(recognize):
    """Every text row read on the frame minus the UID corner, each ``(text without whitespace, box, every box it was
    read at)`` (the same text read in both rects in overlapping places is one row, with the larger box). None when a
    read could not run. The texts stay in memory (never logged)."""
    rows = []
    for rect in ROW_RECTS:
        result = recognize(actions.EXPOSED_TEXT, {"roi": list(rect)})
        if result is None:
            return None
        for text, box in actions._blocks(result):
            if in_uid_corner(box):
                continue
            same = next((i for i, (seen, seen_box, _all) in enumerate(rows)
                         if seen == text and _same_block(seen_box, box)), None)
            if same is None:
                rows.append((text, box, [box]))
                continue
            seen, seen_box, every = rows[same]
            every.append(box)
            if box[2] * box[3] > seen_box[2] * seen_box[3]:
                rows[same] = (text, box, every)
    return rows


def _at(box, place, tolerance) -> bool:
    return all(abs(int(a) - int(b)) <= tolerance for a, b in zip(box, place))


def _distance(point, box) -> float:
    x, y = point
    bx, by, bw, bh = box
    dx = max(bx - x, 0, x - (bx + bw - 1))
    dy = max(by - y, 0, y - (by + bh - 1))
    return (dx * dx + dy * dy) ** .5


def danger_near(rows, around, skip=(), inert=False) -> str | None:
    """The first row within pages.FORBIDDEN_MARGIN of ``around`` (every box it was read at) holding a REALM_DANGER
    word, other than the rows in ``skip`` (by identity) and, with ``inert`` (the calendar's card only), a REALM_INERT
    row (Codex p8-unit2-r1, 5: nowhere else)."""
    for row in rows:
        if any(row is other for other in skip) or not REALM_DANGER.search(row[0]) \
                or (inert and REALM_INERT.match(row[0])):
            continue
        if any(pages._within_margin(box, around) for box in row[2]):
            return row[0]
    return None


def quick_cost_row(rows, target):
    """快速挑战's own cost label when exactly one row reads QUICK_COST and every box of it lies at its place relative
    to ``target``; else None."""
    costs = [row for row in rows if QUICK_COST.match(row[0])]
    if len(costs) != 1:
        return None
    (dx, dy), (w, h) = QUICK_COST_OFFSET, QUICK_COST_SIZE
    ok = all(abs(box[0] - target[0] - dx) <= QUICK_COST_SLACK and abs(box[1] - target[1] - dy) <= QUICK_COST_SLACK
             and abs(box[2] - w) <= QUICK_COST_SIZE_SLACK[0] and abs(box[3] - h) <= QUICK_COST_SIZE_SLACK[1]
             for box in costs[0][2])
    return costs[0] if ok else None


def label_guard(node):
    """tap_on_page's ``accept`` for a realm label ``node`` on one tap frame: no reward layer read; the frame's rows read
    and not empty (these pages always show text); no dialog button (取消, 确认, 确定 as a whole row) anywhere; the
    label's own row exactly LABELS[node]; for 困难 and 快速挑战 the selected level's heading 「福鸣之井试炼」; for 快速挑战
    困难 selected (BLESS_HARD_SELECTED); and, as the guard (GuardRefusal with the frame), no REALM_DANGER row within
    pages.FORBIDDEN_MARGIN of the label but its own (and, for 快速挑战, its cost label in place)."""
    from android import dig
    label = LABELS[node]

    def accept(frame, recognize):
        result = recognize(node)
        if not actions._hit(result) or dig.layer_evidence(recognize):
            return False
        if node in (BLESS_HARD, BLESS_QUICK) and not actions._hit(recognize(BLESS_LEVEL)):
            return False  # the selected level 福鸣之井试炼 on both tap frames (Codex p8-unit2-r1, 3)
        if node == BLESS_QUICK and not _hard_selected(recognize):
            return False  # 困难 selected on both tap frames of 快速挑战 (risk 314)
        target = actions._box(result)
        rows = frame_rows(recognize)
        if not rows or any(DIALOG_BUTTON.match(row[0]) for row in rows) or in_uid_corner(target):
            return False
        own = [row for row in rows if row[0] == label and any(_same_block(box, target) for box in row[2])]
        if len(own) != 1:
            return False
        skip = own + ([quick_cost_row(rows, target)] if node == BLESS_QUICK and quick_cost_row(rows, target) else [])
        word = danger_near(rows, target, skip, inert=node == CALENDAR_CARD)
        if word:
            raise pages.GuardRefusal(pages.GUARD_TAP, frame, word)
        return True
    return accept


def read_energy(text: str):
    """``(energy, cap)`` from 「192/350」 (or the dialog's 「227/350+」), else None."""
    match = ENERGY_TEXT.match(re.sub(r"\s", "", text or ""))
    if not match:
        return None
    energy, cap = int(match.group(1)), int(match.group(2))
    return (energy, cap) if energy <= 9999 and cap > 0 else None


def node_energy(recognize, node):
    result = recognize(node)
    blocks = actions._blocks(result) if actions._hit(result) else []
    return read_energy(blocks[0][0]) if len(blocks) == 1 else None


@dataclass(frozen=True)
class Trial:
    """The 「试炼奖励」 dialog as read on one frame."""
    cancel: list
    commit: list
    count: int | None = None
    cost: int | None = None  # the cost line's energy
    times_line: int | None = None  # the cost line's times
    energy: tuple | None = None
    times_left: tuple | None = None

    @property
    def per(self):
        """Energy per time, when the cost line and the count agree; else None."""
        if not (self.count and self.cost and self.times_line == self.count) or self.cost % self.count:
            return None
        return self.cost // self.count

    def values(self):
        return self.count, self.cost, self.times_line, self.energy, self.times_left

    def order(self):
        """What a commit is decided on: the count and the cost line (the energy may refill by one between frames)."""
        return self.count, self.cost, self.times_line


def trial_dialog(screen, recognize):
    """The 「试炼奖励」 dialog on this frame (a Trial with its values), or None. It identifies itself: read_screen calls
    the frame "unknown" (or the page titled exactly 祝福闪光幻境 beneath it), and any page title read through the dim is
    exactly 祝福闪光幻境; the quit dialog's own title, the 兑换奖励 modal's title, a shared forbidden word anywhere (a paid
    screen) and a reward layer are not read; among the frame's rows each TRIAL_ROWS text exactly once with every box at
    its place, no other row holding TRIAL_OTHER wording; 取消 and 注入活跃能量 on one row; 取消's centre at least
    TRIAL_CLEAR from every box of the commit and of any 「N倍」 badge. The quit dialog counts only by its own title: its
    取消 node alone matches this dialog's 取消. A check that could not run refuses."""
    from android import dig, touch_point
    if screen is None or not (screen.kind == "unknown" or pages.is_exactly(screen, BLESS)):
        return None
    if screen.kind == "unknown":
        title = recognize(actions.PAGE_TITLE)
        if title is None or any(text != BLESS for text, _box in actions._blocks(title)):
            return None
    for node in (actions.QUIT_TITLE, actions.REDEEM_TITLE, pages.FORBIDDEN):
        result = recognize(node)
        if result is None or actions._hit(result):
            return None
    if dig.layer_evidence(recognize):
        return None
    rows = frame_rows(recognize)
    if not rows:
        return None
    found = {}
    for text, place in TRIAL_ROWS.items():
        same = [row for row in rows if row[0] == text]
        if len(same) != 1 or not all(_at(box, place, TRIAL_TOLERANCE) for box in same[0][2]):
            return None
        found[text] = same[0]
    if any(TRIAL_OTHER.search(row[0]) and not any(row is own for own in found.values()) for row in rows):
        return None
    cancel, commits = found[TRIAL_CANCEL], found[TRIAL_COMMIT][2]
    point = touch_point(cancel[1])
    if any(in_uid_corner(box) for box in cancel[2]):
        return None
    for box in commits:
        if abs(point[1] - touch_point(box)[1]) >= TRIAL_ROW_DY or _distance(point, box) < TRIAL_CLEAR:
            return None
    if any(TRIAL_BADGE.match(row[0]) and any(_distance(point, box) < TRIAL_CLEAR for box in row[2]) for row in rows):
        return None
    costs = [row for row in rows if TRIAL_COST.match(row[0])]
    cost = times_line = None
    if len(costs) == 1 and all(_at(box, TRIAL_COST_PLACE, TRIAL_TOLERANCE) for box in costs[0][2]):
        match = TRIAL_COST.match(costs[0][0])
        cost, times_line = int(match.group(1)), int(match.group(2))
    count_result = recognize(TRIAL_COUNT)
    counts = actions._blocks(count_result) if actions._hit(count_result) else []
    count = int(counts[0][0]) if len(counts) == 1 and counts[0][0].isdigit() else None
    times = [TRIAL_TIMES.match(row[0]) for row in rows
             if TRIAL_TIMES.match(row[0]) and all(_at(box, TRIAL_TIMES_PLACE, TRIAL_TOLERANCE) for box in row[2])]
    times_left = (int(times[0].group(1)), int(times[0].group(2))) if len(times) == 1 else None
    return Trial(cancel[1], found[TRIAL_COMMIT][1], count, cost, times_line, node_energy(recognize, TRIAL_ENERGY),
                 times_left)


def trial_partial(screen, recognize) -> bool:
    """The 「试炼奖励」 dialog not read whole on this frame yet (drawing in, or a row flickering beside a particle): an
    unknown screen; the quit dialog's own title, the 兑换奖励 modal's title, a shared forbidden word and a reward layer
    not read; among the frame's rows at least one of 「试炼奖励」, 「注入活跃能量换取试炼奖励」 and 「注入活跃能量」 exactly at
    its TRIAL_ROWS place (取消 alone is no evidence: the quit dialog's matches it), no other row holding TRIAL_OTHER
    wording (取消 counts only at its own place) and no energy shortage's wording (TRIAL_SHORT). Another dialog is not
    this. A check that could not run: no. Waited through, never tapped on."""
    if screen is None or screen.kind != "unknown":
        return False
    for node in (actions.QUIT_TITLE, actions.REDEEM_TITLE, pages.FORBIDDEN):
        result = recognize(node)
        if result is None or actions._hit(result):
            return False
    if _layer(recognize):
        return False
    rows = frame_rows(recognize)
    if not rows:
        return False
    own = [row for row in rows if row[0] in TRIAL_ROWS and all(_at(box, TRIAL_ROWS[row[0]], TRIAL_TOLERANCE)
                                                               for box in row[2])]
    if any((TRIAL_OTHER.search(row[0]) and not any(row is mine for mine in own)) or TRIAL_SHORT.search(row[0])
           for row in rows):
        return False
    return any(row[0] in (TRIAL_TITLE, TRIAL_LINE, TRIAL_COMMIT) for row in own)


def committable(screen, recognize):
    """The 「试炼奖励」 dialog on a commit tap frame, recognised positively (Codex p8-spend-r1, finding 1): read_screen's
    exact CONFIRM_LIKE reason for an unknown screen (the duplicate-login and quit checks ran and only the dialog's 取消
    matched); the 「重复登录提醒」 check run and negative; trial_dialog (the title, the line, both buttons in place, no
    other dialog's wording, no reward layer, no forbidden word) with the count, the cost line and the energy all read
    and agreeing (Trial.per); the shared ✕ template not matched, or matched only at TRIAL_MODAL_CLOSE; no TRIAL_OFFER
    row and no shared forbidden word (pages.FORBIDDEN_WORDS) in any row; no REALM_DANGER row inside TRIAL_PANEL but
    the dialog's own. The Trial, or None (a check that could
    not run: None)."""
    if screen is None or screen.kind != "unknown" or screen.reason != actions.CONFIRM_LIKE:
        return None
    if actions.duplicate_login(recognize) is not False:
        return None
    trial = trial_dialog(screen, recognize)
    if trial is None or trial.per is None or trial.energy is None:
        return None
    if not close_marks_only_at(recognize, TRIAL_MODAL_CLOSE) or not regions_read(recognize, TRIAL_COMMIT):
        return None
    rows = frame_rows(recognize)
    # The shared forbidden words too, on the rows already read (Codex p8-spend-r3, 1: the full-frame FORBIDDEN read
    # may miss a word these regional reads found).
    if not rows or any(TRIAL_OFFER.search(row[0]) or re.search(pages.FORBIDDEN_WORDS, row[0]) for row in rows):
        return None
    own = [row for row in rows if row[0] in (TRIAL_LINE, TRIAL_COMMIT)
           or (TRIAL_COST.match(row[0]) and all(_at(box, TRIAL_COST_PLACE, TRIAL_TOLERANCE) for box in row[2]))]
    x, y, w, h = TRIAL_PANEL
    for row in rows:
        if REALM_DANGER.search(row[0]) and not any(row is mine for mine in own) and any(
                x <= bx + bw / 2 < x + w and y <= by + bh / 2 < y + h for bx, by, bw, bh in row[2]):
            return None
    return trial


def close_marks_only_at(recognize, place) -> bool:
    """The shared ✕ template (actions.MODAL_CLOSE) ran and every box it matched (each filtered match, not only the
    best: Codex p8-spend-r2, 1) lies within TRIAL_MODAL_SLACK of ``place``; ``place`` None: no match at all."""
    close = recognize(actions.MODAL_CLOSE)
    if close is None:
        return False
    if not actions._hit(close):
        return True
    boxes = [list(getattr(row, "box", None) or []) for row in pages._rows(close) if row is not None]
    return place is not None and bool(boxes) and all(len(box) == 4 and _at(box, place, TRIAL_MODAL_SLACK)
                                                     for box in boxes)


def regions_read(recognize, text) -> bool:
    """Each region frame_rows reads (ROW_RECTS) ran and read ``text`` (the button about to be tapped, which lies in
    both): a region whose OCR came back empty cannot hide an offer word from the commit's scan (Codex p8-spend-r2,
    2: a failed inference may return zero rows)."""
    for rect in ROW_RECTS:
        result = recognize(actions.EXPOSED_TEXT, {"roi": list(rect)})
        if result is None or not any(found == text for found, _box in actions._blocks(result)):
            return False
    return True


@dataclass
class Overflow:
    """The 「祝福闪光数量溢出」 dialog as read on one frame: 取消's box and the capacity line's two numbers."""
    cancel: list
    capacity: tuple


def _matches(pattern, text) -> bool:
    return pattern == text if isinstance(pattern, str) else bool(pattern.match(text))


def overflow_dialog(screen, recognize):
    """The 「祝福闪光数量溢出」 dialog on this frame (an Overflow), or None: read_screen's exact actions.CONFIRM_LIKE
    reason; any page title read through the dim exactly 祝福闪光幻境; the 重复登录提醒, the quit dialog's title, the 兑换奖励
    modal's title and the shared forbidden words each checked and not read; no reward layer; the shared ✕ template
    matched only at OVERFLOW_CLOSE (or not at all); each region of frame_rows read 取消; then the rows as described at
    OVERFLOW_ROWS. A check that could not run refuses."""
    from android import dig, touch_point
    if screen is None or screen.kind != "unknown" or screen.reason != actions.CONFIRM_LIKE:
        return None
    if actions.duplicate_login(recognize) is not False:
        return None
    title = recognize(actions.PAGE_TITLE)
    if title is None or any(text != BLESS for text, _box in actions._blocks(title)):
        return None
    for node in (actions.QUIT_TITLE, actions.REDEEM_TITLE, pages.FORBIDDEN):
        result = recognize(node)
        if result is None or actions._hit(result):
            return None
    if dig.layer_evidence(recognize) or not close_marks_only_at(recognize, OVERFLOW_CLOSE) \
            or not regions_read(recognize, OVERFLOW_CANCEL):
        return None
    rows = frame_rows(recognize)
    if not rows:
        return None
    found = []
    for pattern, place in OVERFLOW_ROWS:
        same = [row for row in rows if _matches(pattern, row[0])]
        if len(same) != 1 or not all(_at(box, place, OVERFLOW_TOLERANCE) for box in same[0][2]):
            return None
        found.append(same[0])
    _title, capacity, question, cancel, confirm = found

    def own(row):
        return any(row is mine for mine in found)
    if any(OVERFLOW_OTHER.search(row[0]) and not own(row) for row in rows):
        return None
    if any(TRIAL_OFFER.search(row[0]) or re.search(pages.FORBIDDEN_WORDS, row[0]) for row in rows):
        return None
    x, y, w, h = OVERFLOW_PANEL
    for row in rows:
        if REALM_DANGER.search(row[0]) and row is not question and row is not confirm and any(
                x <= bx + bw / 2 < x + w and y <= by + bh / 2 < y + h for bx, by, bw, bh in row[2]):
            return None
    if any(in_uid_corner(box) for box in cancel[2]):
        return None
    point = touch_point(cancel[1])
    for box in confirm[2]:
        if abs(point[1] - touch_point(box)[1]) >= TRIAL_ROW_DY or _distance(point, box) < TRIAL_CLEAR:
            return None
    numbers = OVERFLOW_CAPACITY.match(capacity[0])
    return Overflow(cancel[1], (int(numbers.group(1)), int(numbers.group(2))))


def overflow_guard(screen, recognize) -> str | None:
    """tap_on_layer's guard for the overflow dialog's 取消: a shared forbidden word or a REALM_DANGER row within
    pages.FORBIDDEN_MARGIN of 取消 (every box it was read at). A check that could not run refuses."""
    if overflow_dialog(screen, recognize) is None:
        return "检查不了要点的地方附近有没有危险按钮"
    rows = frame_rows(recognize)
    own = next(row for row in rows if row[0] == OVERFLOW_CANCEL)
    for box in own[2]:
        word = pages._forbidden_near(recognize, box) or danger_near(rows, box, [own])
        if word:
            return word
    return None


def commit_guard(screen, recognize) -> str | None:
    """tap_on_layer's guard for 注入活跃能量 on one tap frame: a shared forbidden word, or a REALM_DANGER row within
    pages.FORBIDDEN_MARGIN of the button (every box it was read at), the button's own row and the dialog's own cost
    line in place excepted. A check that could not run refuses."""
    return _dialog_guard(screen, recognize, TRIAL_COMMIT)


def cancel_guard(screen, recognize) -> str | None:
    """The same guard around 取消."""
    return _dialog_guard(screen, recognize, TRIAL_CANCEL)


def _dialog_guard(screen, recognize, label):
    if trial_dialog(screen, recognize) is None:
        return "检查不了要点的地方附近有没有危险按钮"
    rows = frame_rows(recognize)
    own = next(row for row in rows if row[0] == label)
    costs = [row for row in rows if TRIAL_COST.match(row[0])]
    skip = [own] + ([costs[0]] if len(costs) == 1 and all(_at(box, TRIAL_COST_PLACE, TRIAL_TOLERANCE)
                                                          for box in costs[0][2]) else [])
    for box in own[2]:
        word = pages._forbidden_near(recognize, box) or danger_near(rows, box, skip)
        if word:
            return word
    return None


def max_guard(screen, recognize) -> str | None:
    """The guard for the stepper's >| (MAX_POINT): the dialog identified, >| matched (TRIAL_MAX) within MAX_SLACK of
    MAX_BOX, no shared forbidden word and no REALM_DANGER row within pages.FORBIDDEN_MARGIN of the point."""
    if trial_dialog(screen, recognize) is None:
        return "检查不了要点的地方附近有没有危险按钮"
    found = recognize(TRIAL_MAX)
    if not actions._hit(found) or not _at(actions._box(found), MAX_BOX, MAX_SLACK):
        return "数量控件不在原处"
    rows = frame_rows(recognize)
    box = [MAX_POINT[0], MAX_POINT[1], 1, 1]
    return pages._forbidden_near(recognize, box) or danger_near(rows, box)


# ---- waiting ----

def _bless_page(screen, recognize) -> bool:
    """The 祝福闪光幻境 page (title exactly so) with the selected level's heading 「福鸣之井试炼」 read."""
    return pages.is_exactly(screen, BLESS) and actions._hit(recognize(BLESS_LEVEL))


def _layer(recognize) -> bool:
    """The 「恭喜获得」 layer's texts read on the frame (dig.layer_evidence; a check that could not run counts)."""
    from android import dig
    return dig.layer_evidence(recognize)


def _hard_selected(recognize) -> bool:
    """The 困难 tab lit as the selected one (BLESS_HARD_SELECTED)."""
    return actions._hit(recognize(BLESS_HARD_SELECTED))


def _titled(title):
    return lambda screen, frame, recognize: pages.is_exactly(screen, title)


def _label_unsettled(page):
    """``unsettled(screen, frame, recognize)`` for a label tap on ``page`` (pages.until_settled): a refusing tap frame
    that is that page (title exactly so) with no reward layer and no dialog button row (取消, 确认, 确定) read, i.e. the
    label, the level heading or the rows not read on that frame (OCR flicker beside a particle): read again. A guard
    refusal, another page or a dialog still stop at once."""
    def unsettled(screen, frame, recognize):
        if not pages.is_exactly(screen, page) or _layer(recognize):
            return False
        rows = frame_rows(recognize)
        return rows is not None and not any(DIALOG_BUTTON.match(row[0]) for row in rows)
    return unsettled


def selected_level(screen, recognize):
    """The selected level on a 祝福闪光幻境 frame (title exactly so): LEVEL when its heading reads (BLESS_LEVEL);
    "other" when the heading's place (LEVEL_PLACE) reads another level's name instead (a row centred there with at
    least two CJK characters and without LEVEL_NAME); None when the heading is not read on this frame (not settled
    yet: a particle beside it) or the frame is no such page."""
    if not pages.is_exactly(screen, BLESS):
        return None
    if actions._hit(recognize(BLESS_LEVEL)):
        return LEVEL
    x, y, w, h = LEVEL_PLACE
    for text, box, _every in frame_rows(recognize) or []:
        cx, cy = box[0] + box[2] / 2, box[1] + box[3] / 2
        if x <= cx <= x + w and y <= cy <= y + h and LEVEL_NAME not in text and actions._cjk(text) >= 2:
            return "other"
    return None


def wait(rt, what, done, source):
    """pages.wait_screen within OPEN_WAIT, a page fading in allowed for pages.FADE_ALLOWANCE; FrameMismatch (with its
    frame) on anything else."""
    return pages.wait_screen(rt, what, done, source, OPEN_WAIT, fade=pages.FADE_ALLOWANCE)


def settled(rt, what, read, key=lambda value: value, timeout=None):
    """Two fresh valid frames SETTLE_GAP apart on which ``read(screen, frame, recognize)`` gives values (not None)
    with the same ``key``: ``(value of the second, frame)``. Within OPEN_WAIT; Stop with the last frame otherwise
    (``timeout``: its text, else 「…一直读不稳」). None when the run stopped."""
    start, previous = time.monotonic(), None
    while not rt.stopped:
        screen, frame, recognize = pages.screen_now(rt)
        if frame is None:
            return None
        if rt._frame_still_valid(frame):
            value = read(screen, frame, recognize)
            if value is not None and previous is not None and key(value) == key(previous[0]):
                return value, frame
            previous = (value, frame) if value is not None else None
            if time.monotonic() - start >= OPEN_WAIT:
                raise Stop(timeout or f"{what}一直读不稳", [frame])
        if not rt.pause(SETTLE_GAP):
            return None
    return None


def wait_dialog(rt):
    """After 快速挑战: fresh frames until one shows the 「试炼奖励」 dialog (trial_dialog). The 祝福闪光幻境 page, frames with
    nothing recognised, a page fading, a frame reading the dialog's title (drawing in) and the dialog not read whole
    yet (trial_partial) are waited through within OPEN_WAIT; anything else stops at once with that frame (an energy
    shortage, another dialog: never seen)."""
    start = time.monotonic()
    while not rt.stopped:
        screen, frame, recognize = pages.screen_now(rt)
        if frame is None:
            return None
        if rt._frame_still_valid(frame):
            if trial_dialog(screen, recognize) is not None:
                return frame
            rows = frame_rows(recognize) or []
            drawing = screen.kind == "unknown" and any(row[0] == TRIAL_TITLE for row in rows)
            if not (pages.is_exactly(screen, BLESS) or pages.nothing_recognised(screen, recognize) or drawing
                    or pages.fading(screen, recognize) or trial_partial(screen, recognize)):
                raise Stop("点了「快速挑战」之后出现的不是认得的「试炼奖励」弹窗（手机上还没见过），没有再点，弹窗如果还开着请手动关掉",
                           [frame])
            if time.monotonic() - start >= OPEN_WAIT:
                raise Stop("点了「快速挑战」之后「试炼奖励」弹窗没有出现（超时）", [frame])
        rt.pause(.3)
    return None


# ---- taps ----

def _locate(label):
    from android import touch_point

    def locate(screen, recognize):
        trial = trial_dialog(screen, recognize)
        if trial is None:
            return None
        return touch_point(trial.cancel if label == TRIAL_CANCEL else trial.commit)
    return locate


def tap_cancel(rt) -> bool:
    """One tap on the dialog's 取消 (pages.tap_on_layer: the dialog identified on both tap frames, the point from each,
    cancel_guard on each), then fresh frames until the 祝福闪光幻境 page shows again.

    The first look and a refusing tap frame on which the dialog is not read whole yet (trial_partial) are read again
    on fresh frames within OPEN_WAIT (pages.until_settled; both tap frames still identify the dialog); the wait after
    the tap also takes the dialog not read whole and the page with its level heading not read yet (title exactly
    祝福闪光幻境, no reward layer). Another dialog, an energy shortage or another screen still stops at once."""
    locate = _locate(TRIAL_CANCEL)
    deadline = time.monotonic() + OPEN_WAIT
    while True:
        screen, frame, recognize = pages.screen_now(rt)
        if frame is None:
            return False
        point = locate(screen, recognize)
        if point is not None:
            break
        if not (trial_partial(screen, recognize) and time.monotonic() < deadline):
            raise Stop("「试炼奖励」弹窗没有停稳，没有点「取消」", [frame])
        if rt.stopped or not rt.pause(pages.SETTLE_STEP):
            return False
    if not pages.until_settled(rt, lambda: pages.tap_on_layer(rt, "「试炼奖励」弹窗", lambda s, r: locate(s, r) is not None,
                                                              point, guard=cancel_guard, locate=locate),
                               lambda s, f, r: trial_partial(s, r), OPEN_WAIT) or rt.stopped:
        return False
    return wait(rt, "点了「取消」", lambda s, f, r: _bless_page(s, r),
                lambda s, f, r: trial_dialog(s, r) is not None or trial_partial(s, r)
                or (pages.is_exactly(s, BLESS) and not _layer(r))) is not None


def tap_max(rt, told) -> bool:
    """One tap on the stepper's >| (MAX_POINT) on two frames that identify the dialog with the account told at the
    start still holding, max_guard on each; no second attempt."""
    def accept(screen, recognize):
        return trial_dialog(screen, recognize) is not None and told.valid(rt)
    return pages.tap_on_layer(rt, "「试炼奖励」弹窗（数量控件）", accept, MAX_POINT, guard=max_guard)


def tap_commit(rt, told, expected, day=None) -> bool:
    """The one committing tap on 「注入活跃能量」: pages.tap_on_layer, decided and confirmed on two fresh frames that both
    identify the dialog with the count and cost line ``expected`` (Trial.order), the energy read and enough for it,
    and the account told at the start still holding,
    the point from each frame (within actions.CONFIRM_TOLERANCE), commit_guard on each, the confirming frame's
    deadline; LayerMismatch with the first tap frame that does not pass, GuardRefusal next to a danger word; never
    tried again. ``day``: the game day the record was written for; each tap frame must still be at least SPEND_MARGIN
    before that day's end (the send follows the confirming frame within actions.CONFIRM_DEADLINE_S: Codex p8-unit2-r2,
    1, a stall between the record and the tap)."""
    from account_state import game_day
    locate_commit = _locate(TRIAL_COMMIT)
    screen, frame, recognize = pages.screen_now(rt)
    if frame is None:
        return False
    point = locate_commit(screen, recognize)
    if point is None:
        raise Stop("「试炼奖励」弹窗没有停稳，没有点「注入活跃能量」", [frame])

    def locate(screen_, recognize_):
        # The count must still be the maximum the energy allows on this frame (Codex p8-spend-r1, finding 4: a refill
        # past the next multiple between the reads and the tap would otherwise inject less than the maximum).
        trial = committable(screen_, recognize_)
        if trial is None or trial.order() != expected \
                or trial.energy[0] // trial.per != trial.count or not told.valid(rt) \
                or (day is not None and game_day(now() + SPEND_MARGIN) != day):
            return None
        return locate_commit(screen_, recognize_)
    return pages.tap_on_layer(rt, "「试炼奖励」弹窗（注入活跃能量）", lambda s, r: locate(s, r) is not None, point,
                              guard=commit_guard, locate=locate)


# ---- the record ----

def data_root():
    from android.paths import DATA_ROOT
    return DATA_ROOT


class SpendRecord(claim_records.PendingRecord):
    """The spend sent for one game account (SPEND_KEY) on a game day: no second spend that game day, whether or not it
    was seen to land (what follows the commit has never been seen); an entry of an earlier game day is cleared."""

    def __init__(self, root, binding):
        super().__init__(root, binding, PENDING_NAME, (SPEND_KEY,), PENDING_BROKEN)

    def spent_today(self) -> bool:
        from android.daily import sent_on_earlier_day
        entry = self.load()["pending"].get(SPEND_KEY)
        if entry is None:
            return False
        if sent_on_earlier_day(entry, now()):
            self.clear(SPEND_KEY)
            return False
        return True


def now():
    return datetime.now(timezone.utc)


def near_reset(moment) -> bool:
    """Whether the game's daily reset falls within SPEND_MARGIN after ``moment``."""
    from account_state import game_day
    return game_day(moment + SPEND_MARGIN) != game_day(moment)


def sent_inputs():
    """claim_records.sent_inputs (here, so that the tests can count this task's inputs)."""
    return claim_records.sent_inputs()


# ---- the task ----

def open_dialog(rt):
    """HUD -> 奇想日历 (energy read) -> 幻境挑战 -> 祝福闪光幻境 (福鸣之井试炼 selected) -> 困难 -> 快速挑战 -> the dialog.
    ``(energy, cap)`` of the calendar and the dialog's frame; ``("low", (energy, cap))`` when the energy is below
    MIN_ENERGY (nothing tapped past the calendar); None when the run stopped."""
    if not pages.tap_shortcut(rt, "calendar") or rt.stopped:
        return None
    if wait(rt, "打开奇想日历", _titled(CALENDAR), lambda s, f, r: s is not None and s.kind == "hud") is None:
        return None
    read = settled(rt, "奇想日历上的活跃能量",
                   lambda s, f, r: node_energy(r, CALENDAR_ENERGY) if pages.is_exactly(s, CALENDAR) else None)
    if read is None:
        return None
    energy = read[0]
    if energy[0] < MIN_ENERGY:
        return "low", energy
    # Each label tap: a refusing tap frame of its page that is not settled yet (_label_unsettled: the label, the level
    # heading or 困难's lit tile not read beside a particle) is decided again within OPEN_WAIT (pages.until_settled);
    # both tap frames still need everything (label_guard). A guard refusal, a dialog or another screen stop at once.
    for page, node, then in ((CALENDAR, CALENDAR_CARD, HUB), (HUB, HUB_BLESS, BLESS)):
        if not pages.until_settled(rt, lambda page=page, node=node: pages.tap_on_page(
                rt, page, node, accept=label_guard(node), retry=False, exact=True), _label_unsettled(page),
                OPEN_WAIT) or rt.stopped:
            return None
        if wait(rt, f"打开{then}", _titled(then), _titled(page)) is None:
            return None
    # The heading not read on a frame is not settled yet (None); another level read on two frames stops, and so does a
    # heading that never reads within OPEN_WAIT (with the same text).
    level = settled(rt, "祝福闪光幻境上选中的关卡", lambda s, f, r: selected_level(s, r), timeout=LEVEL_STOP)
    if level is None or rt.stopped:
        return None
    if level[0] != LEVEL:
        raise Stop(LEVEL_STOP, [level[1]])
    bless = _label_unsettled(BLESS)
    for node in (BLESS_HARD, BLESS_QUICK):
        # 快速挑战 is decided again only while 困难 shows selected: a frame with 困难 not lit is no flicker (risk 314).
        unsettled = bless if node == BLESS_HARD else lambda s, f, r: bless(s, f, r) and _hard_selected(r)
        if not pages.until_settled(rt, lambda node=node: pages.tap_on_page(
                rt, BLESS, node, accept=label_guard(node), retry=False, exact=True), unsettled, OPEN_WAIT) \
                or rt.stopped:
            return None
        # After 困难 (its touch confirmed by the device inside tap_on_page) the page must show 「福鸣之井试炼」 with 困难
        # selected (risk 314): the page (title exactly so, no reward layer) with another difficulty still lit or its
        # heading not read yet and transition frames are waited through within OPEN_WAIT, anything else stops with
        # its frame.
        if node == BLESS_HARD and wait(rt, "点了「困难」", lambda s, f, r: _bless_page(s, r) and _hard_selected(r),
                                       lambda s, f, r: pages.is_exactly(s, BLESS) and not _layer(r)) is None:
            return None
    frame = wait_dialog(rt)
    return None if frame is None or rt.stopped else (energy, frame)


def read_dialog(rt, what="「试炼奖励」弹窗"):
    """The dialog's values read the same on two frames: ``(Trial, frame)``, the count, the cost line and the energy all
    read and agreeing (Trial.per). Stop otherwise."""
    def read(screen, _frame, recognize):
        trial = trial_dialog(screen, recognize)
        return trial if trial is not None and trial.per is not None and trial.energy is not None else None
    return settled(rt, what, read, key=Trial.values)


def plan_text(trial) -> str:
    per, energy = trial.per, trial.energy[0]
    times = energy // per
    left = f"，今日剩余高倍次数 {trial.times_left[0]}/{trial.times_left[1]}" if trial.times_left else ""
    return (f"活跃能量 {energy}/{trial.energy[1]}，每次消耗 {per}{left}；按能量最多能注入 {times} 次（共 {times * per} 活跃能量）")


def keep_after(rt) -> int:
    saved = 0
    for index, gap in enumerate(AFTER_COMMIT_GAPS):
        if gap and not rt.pause(gap):
            break
        _screen, frame, _recognize = pages.screen_now(rt)
        if frame is None:
            break
        reference = rt.diagnostic(f"android_realm_after_commit_{index}", "点了「注入活跃能量」之后的画面（还没见过，没有再点）",
                                  image=frame)
        saved += isinstance(reference, dict) and reference.get("image_status") == "saved"
    return saved


def page_energy(recognize):
    """The page's own energy (PAGE_ENERGY_AREA) as ``(energy, cap)``, or None (not read exactly once there)."""
    x, y, w, h = PAGE_ENERGY_AREA
    found = [read_energy(text) for text, box, _every in frame_rows(recognize) or []
             if x <= box[0] + box[2] / 2 < x + w and y <= box[1] + box[3] / 2 < y + h and ENERGY_TEXT.match(text)]
    return found[0] if len(found) == 1 and found[0] is not None else None


def _overflow_drawing(screen, recognize) -> bool:
    return screen is not None and screen.kind == "unknown" and any(
        row[0] == OVERFLOW_TITLE for row in frame_rows(recognize) or [])


def watch_after(rt):
    """After the commit: fresh frames within OPEN_WAIT while the 「试炼奖励」 dialog still shows (whole or not read
    whole yet) or the overflow dialog's title draws in; the overflow dialog recognised (overflow_dialog): that
    Overflow; anything else, or the time out: None (the frames after the commit are then kept as before)."""
    start = time.monotonic()
    while not rt.stopped:
        screen, frame, recognize = pages.screen_now(rt)
        if frame is None:
            return None
        if rt._frame_still_valid(frame):
            found = overflow_dialog(screen, recognize)
            if found is not None:
                return found
            if time.monotonic() - start >= OPEN_WAIT or not (
                    trial_dialog(screen, recognize) is not None or trial_partial(screen, recognize)
                    or _overflow_drawing(screen, recognize)):
                return None
        if not rt.pause(.3):
            return None
    return None


def leave_overflow(rt, record, energy, found):
    """The overflow dialog after the commit (nothing injected): one tap on its 取消 (pages.tap_on_layer: the dialog
    recognised on both tap frames, the point from each, overflow_guard on each; never 确认, never its ✕); then the
    「试炼奖励」 dialog again (its 取消 by tap_cancel) or the 祝福闪光幻境 page; anything else stops there with its
    frame (FrameMismatch). On the page the energy must read ``energy`` (or one more: a refill) on two frames before
    the record is taken back (else Stop, the record kept); then the back arrows to the HUD. ``(capacity, energy read)``
    when the HUD is reached, None when the run stopped or the way back did not reach it."""
    from android import touch_point

    def locate(screen, recognize):
        shown = overflow_dialog(screen, recognize)
        return None if shown is None else touch_point(shown.cancel)
    if not pages.tap_on_layer(rt, "「祝福闪光数量溢出」弹窗（取消）", lambda s, r: locate(s, r) is not None,
                              touch_point(found.cancel), guard=overflow_guard, locate=locate) or rt.stopped:
        return None
    shown = wait(rt, "点了溢出框的「取消」", lambda s, f, r: trial_dialog(s, r) is not None or _bless_page(s, r),
                 lambda s, f, r: overflow_dialog(s, r) is not None or _overflow_drawing(s, r) or trial_partial(s, r)
                 or (pages.is_exactly(s, BLESS) and not _layer(r)))
    if shown is None or rt.stopped:
        return None
    if trial_dialog(shown[0], shown[2]) is not None and (not tap_cancel(rt) or rt.stopped):
        return None
    read = settled(rt, "祝福闪光幻境上的活跃能量",
                   lambda s, f, r: page_energy(r) if _bless_page(s, r) else None)
    if read is None or rt.stopped:
        return None
    after = read[0]
    if not energy[0] <= after[0] <= energy[0] + 1:
        raise Stop(f"「祝福闪光数量溢出」框取消之后，活跃能量从 {energy[0]} 变成了 {after[0]}，没法确认没有注入；"
                   f"今天的注入记录留着，停在祝福闪光幻境上，请在游戏里看一下", [read[1]])
    record.clear(SPEND_KEY)
    if not back_home(rt) or rt.stopped:
        return None
    return found.capacity, after


def back_home(rt) -> bool:
    """The back arrows of 祝福闪光幻境, 幻境挑战 and 奇想日历 to the HUD (pages.to_hud, one attempt per arrow, the page
    left before the next; any other page stops)."""
    stopped_on = []

    def accept(title, _frame, _recognize):
        return any(pages.same_title(title, known) for known in TITLES)
    if pages.to_hud(rt, 4, single=True, accept=accept, rejected=lambda frame, reason: stopped_on.append((frame, reason))):
        return True
    if stopped_on and not rt.stopped:
        raise Stop(f"返回大世界时停下了：{stopped_on[0][1]}", [stopped_on[0][0]])
    return False


def spend(rt, told, trial, frame) -> bool:
    """The switch on: Max, the count read again, the record, the one commit, the frames after it; stops by design."""
    per, energy = trial.per, trial.energy[0]
    times = energy // per
    record = SpendRecord(data_root(), told)
    if record.spent_today():
        rt.log(f"{NAME}：今天已经点过一次「注入活跃能量」（之后的画面没有确认过），为免重复，这次没有再注入。")
        return tap_cancel(rt) and back_home(rt) and False
    if trial.count != times and not tap_max(rt, told):
        return False
    if rt.stopped:
        return False
    after = read_dialog(rt, "点了数量控件之后的「试炼奖励」弹窗")
    if after is None or rt.stopped:
        return False
    trial, frame = after
    if trial.count != times or trial.per != per or trial.energy[0] // per != times:
        rt.diagnostic("android_realm_count", "数量和按能量算的不一样，没有注入", image=frame)
        if tap_cancel(rt) and back_home(rt):
            rt.log(f"{NAME}：点了数量控件之后次数是 {trial.count}，不是按能量算的 {times} 次，没有注入，已取消并回到大世界。本项未完成。")
        return False
    if near_reset(now()):
        if tap_cancel(rt) and back_home(rt):
            rt.log(f"{NAME}：离游戏每天 4 点的刷新不到 {SPEND_MARGIN.seconds // 60} 分钟，为免记录算到前一天，这次没有注入，已取消并回到大世界。本项未完成。")
        return False
    from account_state import game_day
    day = game_day(now())
    record.mark(SPEND_KEY)  # before the tap: a record that cannot be written sends nothing
    before = sent_inputs()
    try:
        sent = tap_commit(rt, told, trial.order(), day)
    except BaseException:
        after_count = sent_inputs()
        claim_records.take_back_if_unsent(before, after_count, lambda: record.clear(SPEND_KEY))
        if not provably_unsent(before, after_count):  # the commit may have gone out: no later task starts
            end_run(rt)
        raise
    if not sent:
        after_count = sent_inputs()
        claim_records.take_back_if_unsent(before, after_count, lambda: record.clear(SPEND_KEY))
        if not provably_unsent(before, after_count):
            end_run(rt)
        return False
    home = False  # the overflow left by reviewed targets and the HUD reached: the run goes on
    try:  # whatever else happens after the send (a stop screen in the captures, a failing report), the run ends here
        if rt.stopped:
            return False
        found = watch_after(rt)
        if rt.stopped:
            return False
        if found is not None:
            left = leave_overflow(rt, record, trial.energy, found)
            if left is None or rt.stopped:
                return False
            (full, cap), (now_energy, now_cap) = left
            home = True
            rt.log(f"{NAME}：祝福闪光已满（{full}/{cap}），游戏没有注入（活跃能量仍是 {now_energy}/{now_cap}）。"
                   f"已在「祝福闪光数量溢出」框点了「取消」（没有去消耗），撤回了今天的注入记录，回到了大世界。"
                   f"要注入，请先在游戏里用掉一些祝福闪光。本项未完成。")
            return False
        saved = keep_after(rt)
        if rt.stopped:
            return False
        rt.log(f"{NAME}：已点了一次「注入活跃能量」（{times} 次，共 {times * per} 活跃能量）。之后的画面在安卓上还没见过，这一版点完就停下，"
               f"不再点别的，也不返回；{'之后的画面已保存' if saved else '之后的画面没能保存'}。这一轮后面的任务也不再开始"
               f"（游戏停在没见过的画面上）。请在游戏里看一下。本项未完成。")
        return False
    finally:
        if not home:
            end_run(rt)


def provably_unsent(before, after) -> bool:
    """The input counts before and after the commit call prove nothing went down (claim_records.take_back_if_unsent's
    rule)."""
    return before is not None and after is not None and before == after


def end_run(rt) -> None:
    """After the committing tap went out: the whole run ends here (the orchestrator 12-10, Codex p8-spend-r1, finding
    3): what follows the commit has never been seen, so no later task of the batch may start from it. The tasker's
    queue is stopped (device.post_stop_unless_lift_queued, as a closed game window stops it); when that cannot be
    posted (no tasker, a lift still queued, an error) this process sends nothing more (DeviceInputState.halt)."""
    from android.device import post_stop_unless_lift_queued
    tasker = getattr(getattr(rt, "context", None), "tasker", None)
    posted = False
    if tasker is not None:
        try:
            posted = bool(post_stop_unless_lift_queued(tasker))
        except Exception:
            posted = False
    if not posted:
        halt_inputs()


def halt_inputs() -> None:
    """This process sends nothing more (DeviceInputState.halt)."""
    from android.device import device_input
    device_input().halt()


def flow(rt) -> bool:
    from android import account, options
    on = options.switch_on(rt, options.REALM_SPEND)
    rejected = []
    if not pages.to_hud(rt, single=True, rejected=lambda frame, reason: rejected.append((frame, reason))):
        if rejected and not rt.stopped:
            raise Stop(f"开始前没能回到大世界：{rejected[0][1]}", [rejected[0][0]])
        return False
    told = None
    if on:
        try:
            told = account.identify(rt)
        except account.Unidentified as error:
            raise Stop(f"{account.refusal(error)}，不知道是哪个账号的注入记录，没有打开幻境", error.frames) from None
        if told is None or rt.stopped:
            return False
        if SpendRecord(data_root(), told).spent_today():
            rt.log(f"{NAME}：今天已经点过一次「注入活跃能量」（之后的画面没有确认过），为免重复，这次没有再打开幻境。")
            return True
    opened = open_dialog(rt)
    if opened is None or rt.stopped:
        return False
    if opened[0] == "low":
        energy = opened[1]
        if not back_home(rt) or rt.stopped:
            return False
        rt.log(f"{NAME}：活跃能量 {energy[0]}/{energy[1]}，不够一次快速挑战（{MIN_ENERGY}），没有挑战。")
        return True
    read = read_dialog(rt)
    if read is None or rt.stopped:
        return False
    trial, frame = read
    if trial.energy[0] < trial.per:
        on = False  # nothing to spend: report and leave
    if not on:
        if not tap_cancel(rt) or rt.stopped or not back_home(rt) or rt.stopped:
            return False
        rt.log(f"{NAME}：{plan_text(trial)}。「注入活跃能量」默认关闭，这次没有注入，已取消并回到大世界。")
        return True
    if not told.valid(rt):
        raise Stop("开始时认出游戏账号之后焦点变过，没法确认还是同一个账号，没有注入", [frame])
    rt.log(f"{NAME}：{plan_text(trial)}。")
    return spend(rt, told, trial, frame)


def run(rt) -> bool:
    from navigation.models import NavigationError
    rt.log(f"{NAME}（安卓）：读取活跃能量和快速挑战的「试炼奖励」。")
    try:
        return bool(flow(rt)) and not rt.stopped
    except Stop as error:
        for index, frame in enumerate(error.frames):
            rt.diagnostic(f"android_realm_stop_{index}", str(error), image=frame)
        fail(rt, str(error))
    except pages.FrameMismatch as error:  # a tap or wait frame that was not the expected state: nothing sent, no retry
        rt.diagnostic("android_realm_stop_0", str(error), image=error.frame)
        fail(rt, str(error))
    except (pages.GuardRefusal, actions.ScreenUnrecognised, NavigationError) as error:
        frame = getattr(error, "frame", None)
        if frame is not None:
            rt.diagnostic("android_realm_stop_0", pages.diagnostic_reason(error), image=frame)
        fail(rt, str(error))
    except RecordError as error:  # the tap it guards was not sent
        fail(rt, str(error))
    return False


def fail(rt, reason) -> bool:
    from android.device import android_user_stop
    if not rt.stopped and not android_user_stop():  # a user stop is no failure
        rt.log(f"{NAME}：{reason}，本项未完成。")
    return False
