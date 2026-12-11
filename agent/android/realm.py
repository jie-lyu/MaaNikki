"""幻境挑战 on the Android client (MaaNikki_Android_Realm): 活跃能量 spent on 祝福闪光幻境's quick challenge, the plain
fallback of upstream's realm queue (agent/action/realm_queue.py, agent/daily/gameplay.py Gameplay.realm with kind
"bless": the calendar's energy, the realm page, the level 福鸣之井, 困难, 快速挑战, Max, the dialog's commit).

HUD -> 奇想日历 (pages.tap_shortcut) -> the energy read on two settled frames -> the 幻境挑战 card (its label, under the
energy refill timer) -> the 幻境挑战 overview -> 祝福闪光幻境 -> the level already selected must be 「福鸣之井试炼」 (its
heading on the right panel) -> 困难 -> 快速挑战 -> the 「试炼奖励」 dialog, which identifies itself (trial_dialog) -> its
count, cost line and energy read on two frames -> with the switch AndroidRealmSpend off (the default): what a spend
would do is reported (how many times the energy allows, how much energy), then the dialog's 取消 and the back arrows of
祝福闪光幻境, 幻境挑战 and 奇想日历 to the HUD.

With the switch on (written from upstream's flow; run once on the device 12-10 01:23 on 「“理想之城”试炼」: the count
stepped to 5, one commit, 230 -> 30 energy): the account told on the HUD at the start;
the dialog's count set to the maximum by one tap on the stepper's right end (>|, MAX_POINT); the count read again on
two frames must be what the energy allows (energy // cost per time) and the cost line must say so, else 取消 and back,
nothing spent; then the one committing tap 「注入活跃能量」, decided and confirmed on two frames that both identify the
dialog with that count (pages.tap_on_layer), guarded like the mail claim (no shared forbidden word and no REALM_DANGER
row within pages.FORBIDDEN_MARGIN of the button but its own row and the dialog's own cost line in place), the
per-account record (SpendRecord: one spend per account and game day) written before it, taken back only when the input
count proves nothing went down, no retry. What follows the commit: the 「恭喜获得」 layer (device 12-10 01:24) closed at
redeem.DISMISS_POINT as the mail's (close_layer), the page's energy read lower by what was injected, the record kept
for the day, the back arrows to the HUD, and the run goes on (after_layer); the 「祝福闪光数量溢出」 dialog (device 12-10
00:46) left by its 取消 (leave_overflow); anything else: the next frames saved, the task and the run stop there.

The level (the option AndroidRealmLevel, see the level section): the list's last entry by default, or 福鸣之井试炼.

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
TRIAL_ENERGY = "MaaNikki_Android_TrialEnergy"  # 「227/350+」 in the dialog (its roi: TRIAL_ENERGY_AREA)
# The dialog's energy is read from the frame's rows centred in the node's roi (area_energy): on the device 12-10 01:19
# the node's own OCR over that roi read nothing on two frames whose whole-frame rows read 「229/350+」 at [842,92,148,33].
TRIAL_ENERGY_AREA = (824, 80, 190, 56)
TRIAL_MAX = "MaaNikki_Android_TrialMax"  # the stepper's >|, by its pixels (trial_max.png)
NODES = (CALENDAR_ENERGY, CALENDAR_CARD, HUB_BLESS, BLESS_LEVEL, BLESS_HARD, BLESS_HARD_SELECTED, BLESS_QUICK,
         TRIAL_COUNT, TRIAL_ENERGY, TRIAL_MAX)
LABELS = {CALENDAR_CARD: "幻境挑战", HUB_BLESS: "祝福闪光幻境", BLESS_HARD: "困难", BLESS_QUICK: "快速挑战"}
LEVEL = "福鸣之井试炼"
LEVEL_PLACE = (660, 125, 250, 65)  # BLESS_LEVEL's roi: where the selected level's heading reads (selected_level)
LEVEL_NAME = "福鸣之井"  # a heading holding it is this level read with a particle beside it, never another level
LEVEL_STOP = f"祝福闪光幻境上选中的不是「{LEVEL}」（选别的关卡还没做），没有点"
ENERGY_TEXT = re.compile(r"^(\d{1,4})[/／](\d{2,4})[+十]?$")  # the dialog's 「+」 read once as 「十」 (device 12-10)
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
LAYER = "layer"  # watch_after: the 「恭喜获得」 layer after the commit
INJECT_REFILL = 2  # the page's energy after the layer may be this much above (energy - injected): a refill meanwhile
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


def label_guard(node, level=None):
    """tap_on_page's ``accept`` for a realm label ``node`` on one tap frame: no reward layer read; the frame's rows read
    and not empty (these pages always show text); no dialog button (取消, 确认, 确定 as a whole row) anywhere; the
    label's own row exactly LABELS[node]; for 困难 and 快速挑战 ``level`` selected (level_on_frame; by default
    福鸣之井试炼's heading); for 快速挑战
    困难 selected (BLESS_HARD_SELECTED); and, as the guard (GuardRefusal with the frame), no REALM_DANGER row within
    pages.FORBIDDEN_MARGIN of the label but its own (and, for 快速挑战, its cost label in place)."""
    from android import dig
    label = LABELS[node]

    def accept(frame, recognize):
        result = recognize(node)
        if not actions._hit(result) or dig.layer_evidence(recognize):
            return False
        if node in (BLESS_HARD, BLESS_QUICK) and not level_on_frame(frame, recognize, level or FUMING):
            return False  # the level selected on both tap frames (Codex p8-unit2-r1, 3; the level option 12-10)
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


def trial_dialog(screen, recognize, page=BLESS):
    """The 「试炼奖励」 dialog on this frame (a Trial with its values), or None. It identifies itself: read_screen calls
    the frame "unknown" (or the page titled exactly ``page`` beneath it: 祝福闪光幻境, or 魔物试炼幻境 for android.monster,
    whose quick challenge opens the same dialog), and any page title read through the dim is exactly ``page``; the quit dialog's own title, the 兑换奖励 modal's title, a shared forbidden word anywhere (a paid
    screen) and a reward layer are not read; among the frame's rows each TRIAL_ROWS text exactly once with every box at
    its place, no other row holding TRIAL_OTHER wording; 取消 and 注入活跃能量 on one row; 取消's centre at least
    TRIAL_CLEAR from every box of the commit and of any 「N倍」 badge. The quit dialog counts only by its own title: its
    取消 node alone matches this dialog's 取消. A check that could not run refuses."""
    from android import dig, touch_point
    if screen is None or not (screen.kind == "unknown" or pages.is_exactly(screen, page)):
        return None
    if screen.kind == "unknown":
        title = recognize(actions.PAGE_TITLE)
        if title is None or any(text != page for text, _box in actions._blocks(title)):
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
    return Trial(cancel[1], found[TRIAL_COMMIT][1], count, cost, times_line, area_energy(rows, TRIAL_ENERGY_AREA),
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


def committable(screen, recognize, page=BLESS):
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
    trial = trial_dialog(screen, recognize, page)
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


def _dialog_guard(screen, recognize, label, page=BLESS):
    if trial_dialog(screen, recognize, page) is None:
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

def _bless_page(screen, frame, recognize, level) -> bool:
    """The 祝福闪光幻境 page (title exactly so) showing ``level`` selected (level_shown)."""
    return level_shown(screen, frame, recognize, level)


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


# ---- the level (the option AndroidRealmLevel) ----
# 祝福闪光幻境's level list (lead 47's survey, 2026-12-10 00:51-00:53, game 3.0.1): the left column (x 70-500), grouped by
# region (心愿原野, 伊赞之土, 西西亚, each under a header); every entry a dark row about 397x62 (x 100-497) whose name is read
# at x ~115-170 and a fragment of the name's end read again at x ~260 (「炼」, 「试炼」, 「”试炼」, once 「王行宫遗迹试炼」
# inside 「菲洛米亚女王行宫遗迹试炼」). The selected entry's row is light beige: at x 400-480 around its name BGR mean
# 163/204/232, 10th percentile 133/178/213; unselected rows at most 63/74/90 there, the header of the selected entry's
# group 10th percentile 100/157/197. At the list's end the last entry 「“理想之城”试炼」 reads at [170,633,148,27] (under
# 西西亚) and the right panel's heading reads the same name at [708,139,241,37] (LEVEL_PLACE). A 600 ms swipe up by 255 px
# from the blank strip at x 85 (BGR at most 51, std at most 3.1 around (85,455)) scrolls the list; at the end the frames
# after it read the same list (the reverse swipe moved it about 430 px; with the list scrolled up (85,455) lay on a
# group header: BGR mean 92/120/161, no start there).
LEVEL_LAST, LEVEL_FUMING = "last", "fuming"
LIST_AREA = (95, 85, 410, 600)  # an entry's rows are centred inside: the list column, x 95-505, y 85-685
LINE_SLACK = 12  # rows centred within this many pixels of a line's first row belong to that line (a name, its fragment)
LIST_SLACK = 6  # two reads of the list agree when their entries' names match in order, centres within this
LEVEL_PUNCT = re.compile(r"[\s“”\"'‘’「」『』《》〈〉,，.。:：;；·・!！?？、()（）\[\]【】\-—_~～]")
BAND_X, BAND_HALF = (400, 480), 18  # the selected look's sample: x 400-480, the entry name's centre row +-18
SELECTED_P10 = (115, 155, 185)  # the band's BGR 10th percentile at least this: the selected look
STRIP_X = 85
STRIP_STARTS = (455, 430, 480, 405, 505, 380, 530)  # the swipe's candidate start rows, the first clear one taken
STRIP_HALF, STRIP_STD, STRIP_MAX, STRIP_TEXT = 8, 8, 90, 12
SWIPE_RISE, SWIPE_MS = 255, 600
MAX_SWIPES = 10
LIST_UNREAD = "祝福闪光幻境的关卡列表一直读不稳，没有选关卡，也没有点别的"


@dataclass(frozen=True)
class Level:
    """The level the task works on: LEVEL_FUMING (福鸣之井试炼, told by BLESS_LEVEL) or LEVEL_LAST (the list's last
    entry as read at the list's end: its name as read, ``key`` (level_key) and its name's box)."""
    kind: str
    name: str
    key: str = ""
    box: tuple = ()


FUMING = Level(LEVEL_FUMING, LEVEL)


@dataclass(frozen=True)
class Entry:
    """One entry line of the level list on a frame: the widest row of the line as read, its level_key and its box."""
    text: str
    key: str
    box: tuple


def level_key(text: str) -> str:
    """A level name compared without quotes, punctuation and whitespace (「“理想之城”试炼」 -> 「理想之城试炼」)."""
    return LEVEL_PUNCT.sub("", text or "")


def valid_name(key: str) -> bool:
    """A level's name: 「…试炼」 with at least two CJK characters before 试炼."""
    return key.endswith("试炼") and actions._cjk(key[:-2]) >= 2


def _cy(box) -> float:
    return box[1] + box[3] / 2


def list_entries(recognize):
    """The level list's entry lines on a frame, top to bottom: the rows centred in LIST_AREA grouped into lines (a row
    centred within LINE_SLACK of a line's first row joins it), each line read as its widest row; a line whose text
    (level_key) ends with 「炼」 is an entry (every level is 「…试炼」; a fragment alone still makes the line an entry,
    with no valid name). None when the rows could not be read."""
    rows = frame_rows(recognize)
    if rows is None:
        return None
    x, y, w, h = LIST_AREA
    inside = sorted(((text, box) for text, box, _every in rows
                     if x <= box[0] + box[2] / 2 < x + w and y <= _cy(box) < y + h), key=lambda item: _cy(item[1]))
    lines = []
    for text, box in inside:
        if lines and abs(_cy(box) - lines[-1][0]) <= LINE_SLACK:
            lines[-1][1].append((text, box))
        else:
            lines.append((_cy(box), [(text, box)]))
    entries = []
    for _cy_first, members in lines:
        text, box = max(members, key=lambda item: item[1][2])
        if level_key(text).endswith("炼"):
            entries.append(Entry(text, level_key(text), tuple(box)))
    return entries


def same_list(a, b) -> bool:
    """Two reads of the level list agree: as many entries, the same names in order, centres within LIST_SLACK."""
    return a is not None and b is not None and len(a) == len(b) and all(
        x.key == y.key and abs(_cy(x.box) - _cy(y.box)) <= LIST_SLACK for x, y in zip(a, b))


def looks_selected(frame, box) -> bool:
    """The entry whose name is at ``box`` has the selected look on ``frame``: the BAND_X band around the name's centre
    row has a BGR 10th percentile of at least SELECTED_P10 (light beige; unselected rows are dark brown)."""
    import numpy as np
    shape = getattr(frame, "shape", None)
    cy = int(_cy(box))
    if shape is None or len(shape) != 3 or cy - BAND_HALF < 0 or cy + BAND_HALF > shape[0] or BAND_X[1] > shape[1]:
        return False
    band = frame[cy - BAND_HALF:cy + BAND_HALF, BAND_X[0]:BAND_X[1]].reshape(-1, 3)
    low = np.percentile(band, 10, axis=0)
    return all(float(value) >= floor for value, floor in zip(low, SELECTED_P10))


def strip_clear(frame, y) -> bool:
    """The swipe's start (STRIP_X, ``y``) lies on the blank strip left of the entries on ``frame``: the STRIP_HALF patch
    around it flat (every channel's std at most STRIP_STD) and dark (no channel above STRIP_MAX): no button, no header."""
    import numpy as np
    shape, h = getattr(frame, "shape", None), STRIP_HALF
    if shape is None or len(shape) != 3 or y - h < 0 or y + h > shape[0] or STRIP_X - h < 0:
        return False
    patch = frame[y - h:y + h, STRIP_X - h:STRIP_X + h].reshape(-1, 3).astype(np.float32)
    return patch.size > 0 and float(patch.std(0).max()) <= STRIP_STD and float(patch.max()) <= STRIP_MAX


def strip_text_clear(recognize, y) -> bool:
    """No row read on the frame within STRIP_TEXT of the swipe's start (STRIP_X, ``y``); a read that cannot run
    refuses."""
    rows = frame_rows(recognize)
    return rows is not None and not any(
        _distance((STRIP_X, y), box) <= STRIP_TEXT for _text, _box, every in rows for box in every)


def heading_key(recognize):
    """The right panel's level heading (the one row centred in LEVEL_PLACE with at least two CJK characters) as a
    level_key, or None (no such row, or more than one)."""
    x, y, w, h = LEVEL_PLACE
    found = [text for text, box, _every in frame_rows(recognize) or []
             if x <= box[0] + box[2] / 2 <= x + w and y <= _cy(box) <= y + h and actions._cjk(text) >= 2]
    return level_key(found[0]) if len(found) == 1 else None


def level_shown(screen, frame, recognize, level) -> bool:
    """The 祝福闪光幻境 page (title exactly so) showing ``level`` selected. 福鸣之井: its heading read (BLESS_LEVEL). The
    list's last entry: the heading reads its name (level_key) and the list's last entry line on this frame is that name,
    centred within LIST_SLACK of where it was found (the list still at its end), with the selected look."""
    return pages.is_exactly(screen, BLESS) and level_on_frame(frame, recognize, level)


def level_on_frame(frame, recognize, level) -> bool:
    """level_shown without the page's title (a tap frame whose title tap_on_page checks)."""
    if level.kind == LEVEL_FUMING:
        return actions._hit(recognize(BLESS_LEVEL))
    if heading_key(recognize) != level.key:
        return False
    entries = list_entries(recognize)
    if not entries:
        return False
    last = entries[-1]
    return last.key == level.key and abs(_cy(last.box) - _cy(level.box)) <= LIST_SLACK \
        and looks_selected(frame, last.box)


def _no_dialog_rows(recognize) -> bool:
    rows = frame_rows(recognize)
    return rows is not None and not any(DIALOG_BUTTON.match(row[0]) for row in rows)


def _list_read(screen, _frame, recognize):
    """The level list (list_entries) on the 祝福闪光幻境 page with no reward layer and no dialog button, when it holds
    any entry; else None."""
    if not pages.is_exactly(screen, BLESS) or _layer(recognize) or not _no_dialog_rows(recognize):
        return None
    return list_entries(recognize) or None


def swipe_list(rt, start, before) -> bool:
    """One swipe up the level list from (STRIP_X, ``start``) by SWIPE_RISE in SWIPE_MS (pages.swipe_on_page, the exact
    title 祝福闪光幻境): both swipe frames with no reward layer and no dialog button, the start on the blank strip
    (strip_clear, strip_text_clear) and the list as read before (``before``, same_list). A refusing frame of the page in
    that state otherwise (OCR flicker) is decided again within OPEN_WAIT (pages.until_settled); anything else stops."""
    def accept(frame, recognize):
        return not _layer(recognize) and _no_dialog_rows(recognize) and strip_clear(frame, start) \
            and strip_text_clear(recognize, start) and same_list(list_entries(recognize), before)

    def attempt():
        return pages.swipe_on_page(rt, BLESS, (STRIP_X, start), (STRIP_X, start - SWIPE_RISE), duration=SWIPE_MS,
                                   accept=accept, exact=True, deadline=actions.SWIPE_CONFIRM_DEADLINE_S)
    return pages.until_settled(rt, attempt, lambda s, f, r: _list_read(s, f, r) is not None, OPEN_WAIT)


def find_last(rt):
    """The level list scrolled to its end: the list read on two settled frames; then swipes up from the blank strip
    (swipe_list, the start the first of STRIP_STARTS clear on the frame read), each followed by the list read again on
    two settled frames, until a swipe leaves the list as it was (the end), at most MAX_SWIPES. ``(Level, frame)`` of
    the last entry, its name valid (valid_name); Stop with the frame when the list never settles, no start is clear,
    the end is not reached or the last name is not read whole; None when the run stopped."""
    got = settled(rt, "祝福闪光幻境的关卡列表", _list_read, same=same_list, timeout=LIST_UNREAD)
    if got is None or rt.stopped:
        return None
    entries, frame = got
    for _swipe in range(MAX_SWIPES):
        start = next((y for y in STRIP_STARTS if strip_clear(frame, y)), None)
        if start is None:
            raise Stop("祝福闪光幻境的关卡列表左边找不到能下手滑动的空白处，没有滑，也没有选关卡", [frame])
        if not swipe_list(rt, start, entries) or rt.stopped:
            return None
        before = entries
        got = settled(rt, "滑动之后的关卡列表", _list_read, same=same_list, timeout=LIST_UNREAD)
        if got is None or rt.stopped:
            return None
        entries, frame = got
        if same_list(entries, before):
            break
    else:
        raise Stop(f"祝福闪光幻境的关卡列表滑了 {MAX_SWIPES} 次还没到底，没有选关卡", [frame])
    last = entries[-1]
    if not valid_name(last.key):
        raise Stop("祝福闪光幻境的关卡列表最后一项的名字没读全，没有选关卡", [frame])
    return Level(LEVEL_LAST, last.text, last.key, last.box), frame


def entry_aim(level):
    """tap_on_page's ``aim`` for the last entry: on each tap frame the list's last entry line must be ``level``'s name
    centred within LIST_SLACK of where it was found; the point is its name's middle."""
    from android import touch_point

    def aim(_frame, recognize, _box):
        entries = list_entries(recognize)
        if not entries or entries[-1].key != level.key or abs(_cy(entries[-1].box) - _cy(level.box)) > LIST_SLACK:
            return None
        return touch_point(list(entries[-1].box))
    return aim


def entry_guard(level):
    """tap_on_page's ``accept`` for the last entry: no reward layer, no dialog button, and no REALM_DANGER row within
    pages.FORBIDDEN_MARGIN of the entry's name but the rows of its own line (GuardRefusal with the frame)."""
    def accept(frame, recognize):
        if _layer(recognize):
            return False
        rows = frame_rows(recognize)
        if not rows or any(DIALOG_BUTTON.match(row[0]) for row in rows):
            return False
        entries = list_entries(recognize)
        if not entries or entries[-1].key != level.key:
            return False
        box = entries[-1].box
        own = [row for row in rows if abs(_cy(row[1]) - _cy(box)) <= LINE_SLACK and row[1][0] < LIST_AREA[0] + LIST_AREA[2]]
        word = danger_near(rows, list(box), own)
        if word:
            raise pages.GuardRefusal(pages.GUARD_TAP, frame, word)
        return True
    return accept


def select_last(rt):
    """The list's last entry selected (the option's default): find_last; when the list's last entry does not show
    selected on two settled frames (with the heading of its name), one tap on its name (a level tap selects, it spends
    nothing: tap_on_page on the exact page, entry_aim, entry_guard, no retry), then fresh frames until level_shown.
    The Level, or None when the run stopped."""
    found = find_last(rt)
    if found is None or rt.stopped:
        return None
    level, _frame = found
    shown = settled(rt, f"关卡「{level.name}」", lambda s, f, r: level_shown(s, f, r, level)
                    if _list_read(s, f, r) is not None else None, timeout=LIST_UNREAD)
    if shown is None or rt.stopped:
        return None
    if shown[0]:
        return level
    x, y, w, h = level.box
    override = {"roi": [max(0, x - 6), max(0, y - 6), w + 12, h + 12]}
    if not pages.until_settled(rt, lambda: pages.tap_on_page(
            rt, BLESS, actions.EXPOSED_TEXT, override=override, accept=entry_guard(level), retry=False, exact=True,
            aim=entry_aim(level)), lambda s, f, r: _list_read(s, f, r) is not None, OPEN_WAIT) or rt.stopped:
        return None
    if wait(rt, f"点了关卡「{level.name}」", lambda s, f, r: level_shown(s, f, r, level),
            lambda s, f, r: pages.is_exactly(s, BLESS) and not _layer(r)) is None or rt.stopped:
        return None
    return level


def wait(rt, what, done, source):
    """pages.wait_screen within OPEN_WAIT, a page fading in allowed for pages.FADE_ALLOWANCE; FrameMismatch (with its
    frame) on anything else."""
    return pages.wait_screen(rt, what, done, source, OPEN_WAIT, fade=pages.FADE_ALLOWANCE)


def settled(rt, what, read, key=lambda value: value, timeout=None, same=None):
    """Two fresh valid frames SETTLE_GAP apart on which ``read(screen, frame, recognize)`` gives values (not None)
    with the same ``key`` (or, given ``same(a, b)``, that agree by it): ``(value of the second, frame)``. Within OPEN_WAIT; Stop with the last frame otherwise
    (``timeout``: its text, else 「…一直读不稳」). None when the run stopped."""
    start, previous = time.monotonic(), None
    while not rt.stopped:
        screen, frame, recognize = pages.screen_now(rt)
        if frame is None:
            return None
        if rt._frame_still_valid(frame):
            value = read(screen, frame, recognize)
            if value is not None and previous is not None and (
                    same(value, previous[0]) if same is not None else key(value) == key(previous[0])):
                return value, frame
            previous = (value, frame) if value is not None else None
            if time.monotonic() - start >= OPEN_WAIT:
                raise Stop(timeout or f"{what}一直读不稳", [frame])
        if not rt.pause(SETTLE_GAP):
            return None
    return None


def wait_dialog(rt, page=BLESS):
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
            if trial_dialog(screen, recognize, page) is not None:
                return frame
            rows = frame_rows(recognize) or []
            drawing = screen.kind == "unknown" and any(row[0] == TRIAL_TITLE for row in rows)
            if not (pages.is_exactly(screen, page) or pages.nothing_recognised(screen, recognize) or drawing
                    or pages.fading(screen, recognize) or trial_partial(screen, recognize)):
                raise Stop("点了「快速挑战」之后出现的不是认得的「试炼奖励」弹窗（手机上还没见过），没有再点，弹窗如果还开着请手动关掉",
                           [frame])
            if time.monotonic() - start >= OPEN_WAIT:
                raise Stop("点了「快速挑战」之后「试炼奖励」弹窗没有出现（超时）", [frame])
        rt.pause(.3)
    return None


# ---- taps ----

def _locate(label, page=BLESS):
    from android import touch_point

    def locate(screen, recognize):
        trial = trial_dialog(screen, recognize, page)
        if trial is None:
            return None
        return touch_point(trial.cancel if label == TRIAL_CANCEL else trial.commit)
    return locate


def tap_cancel(rt, level, page=BLESS, shown=None) -> bool:
    """One tap on the dialog's 取消 (pages.tap_on_layer: the dialog identified on both tap frames, the point from each,
    cancel_guard on each), then fresh frames until the 祝福闪光幻境 page shows again with ``level`` selected
    (level_shown).

    The first look and a refusing tap frame on which the dialog is not read whole yet (trial_partial) are read again
    on fresh frames within OPEN_WAIT (pages.until_settled; both tap frames still identify the dialog); the wait after
    the tap also takes the dialog not read whole and the page with its level heading not read yet (title exactly
    祝福闪光幻境, no reward layer). Another dialog, an energy shortage or another screen still stops at once.
    ``page`` and ``shown(screen, frame, recognize)`` (the page back with the level selected) for another page that
    opens the same dialog (android.monster)."""
    locate = _locate(TRIAL_CANCEL, page)
    shown = shown or (lambda s, f, r: _bless_page(s, f, r, level))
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
                                                              point, guard=lambda s, r: _dialog_guard(s, r, TRIAL_CANCEL, page),
                                                              locate=locate),
                               lambda s, f, r: trial_partial(s, r), OPEN_WAIT) or rt.stopped:
        return False
    return wait(rt, "点了「取消」", shown,
                lambda s, f, r: trial_dialog(s, r, page) is not None or trial_partial(s, r)
                or (pages.is_exactly(s, page) and not _layer(r))) is not None


def tap_max(rt, told) -> bool:
    """One tap on the stepper's >| (MAX_POINT) on two frames that identify the dialog with the account told at the
    start still holding, max_guard on each; no second attempt."""
    def accept(screen, recognize):
        return trial_dialog(screen, recognize) is not None and told.valid(rt)
    return pages.tap_on_layer(rt, "「试炼奖励」弹窗（数量控件）", accept, MAX_POINT, guard=max_guard)


def tap_commit(rt, told, expected, day=None, page=BLESS, fits=None) -> bool:
    """The one committing tap on 「注入活跃能量」: pages.tap_on_layer, decided and confirmed on two fresh frames that both
    identify the dialog with the count and cost line ``expected`` (Trial.order), the energy read and enough for it,
    and the account told at the start still holding,
    the point from each frame (within actions.CONFIRM_TOLERANCE), commit_guard on each, the confirming frame's
    deadline; LayerMismatch with the first tap frame that does not pass, GuardRefusal next to a danger word; never
    tried again. ``day``: the game day the record was written for; each tap frame must still be at least SPEND_MARGIN
    before that day's end (the send follows the confirming frame within actions.CONFIRM_DEADLINE_S: Codex p8-unit2-r2,
    1, a stall between the record and the tap). ``page`` and ``fits(trial)`` (instead of "the count is the maximum the
    energy allows") for another page that opens the same dialog (android.monster: exactly one time)."""
    from account_state import game_day
    locate_commit = _locate(TRIAL_COMMIT, page)
    fits = fits or (lambda trial: trial.energy[0] // trial.per == trial.count)
    screen, frame, recognize = pages.screen_now(rt)
    if frame is None:
        return False
    point = locate_commit(screen, recognize)
    if point is None:
        raise Stop("「试炼奖励」弹窗没有停稳，没有点「注入活跃能量」", [frame])

    def locate(screen_, recognize_):
        # The count must still be the maximum the energy allows on this frame (Codex p8-spend-r1, finding 4: a refill
        # past the next multiple between the reads and the tap would otherwise inject less than the maximum).
        trial = committable(screen_, recognize_, page)
        if trial is None or trial.order() != expected \
                or not fits(trial) or not told.valid(rt) \
                or (day is not None and game_day(now() + SPEND_MARGIN) != day):
            return None
        return locate_commit(screen_, recognize_)
    return pages.tap_on_layer(rt, "「试炼奖励」弹窗（注入活跃能量）", lambda s, r: locate(s, r) is not None, point,
                              guard=lambda s, r: _dialog_guard(s, r, TRIAL_COMMIT, page), locate=locate)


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

def level_choice(rt) -> str:
    """The option AndroidRealmLevel: LEVEL_FUMING when its switch node is on, else LEVEL_LAST (the default)."""
    from android import options
    return LEVEL_FUMING if options.switch_on(rt, options.REALM_LEVEL_FUMING) else LEVEL_LAST


def open_dialog(rt, choice=LEVEL_FUMING):
    """HUD -> 奇想日历 (energy read) -> 幻境挑战 -> 祝福闪光幻境 -> the level (``choice``: LEVEL_FUMING, 福鸣之井试炼 already
    selected; LEVEL_LAST, the list's last entry, selected by select_last when it is not) -> 困难 -> 快速挑战 offered ->
    快速挑战 -> the dialog. ``((energy, cap) of the calendar, the dialog's frame, the Level)``; ``("low", (energy,
    cap))`` when the energy is below MIN_ENERGY (nothing tapped past the calendar); None when the run stopped."""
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
    if choice == LEVEL_FUMING:
        read = settled(rt, "祝福闪光幻境上选中的关卡", lambda s, f, r: selected_level(s, r), timeout=LEVEL_STOP)
        if read is None or rt.stopped:
            return None
        if read[0] != LEVEL:
            raise Stop(LEVEL_STOP, [read[1]])
        level = FUMING
    else:
        level = select_last(rt)
        if level is None or rt.stopped:
            return None
        # The last entry selected with its heading on two settled frames before anything else is tapped.
        if settled(rt, f"关卡「{level.name}」", lambda s, f, r: True if level_shown(s, f, r, level) else None,
                   timeout=f"祝福闪光幻境上没有稳定地看到关卡「{level.name}」选中，没有点") is None or rt.stopped:
            return None
    bless = _label_unsettled(BLESS)
    for node in (BLESS_HARD, BLESS_QUICK):
        # 快速挑战 is decided again only while 困难 shows selected: a frame with 困难 not lit is no flicker (risk 314).
        unsettled = bless if node == BLESS_HARD else lambda s, f, r: bless(s, f, r) and _hard_selected(r)
        if not pages.until_settled(rt, lambda node=node: pages.tap_on_page(
                rt, BLESS, node, accept=label_guard(node, level), retry=False, exact=True), unsettled, OPEN_WAIT) \
                or rt.stopped:
            return None
        # After 困难 (its touch confirmed by the device inside tap_on_page) the page must show the level with 困难
        # selected (risk 314): the page (title exactly so, no reward layer) with another difficulty still lit or its
        # heading not read yet and transition frames are waited through within OPEN_WAIT, anything else stops with
        # its frame.
        if node == BLESS_HARD:
            if wait(rt, "点了「困难」", lambda s, f, r: _bless_page(s, f, r, level) and _hard_selected(r),
                    lambda s, f, r: pages.is_exactly(s, BLESS) and not _layer(r)) is None:
                return None
            # 快速挑战 offered for this level on 困难 (read the same on two frames): else no other level is tried.
            offered = settled(rt, "「快速挑战」", lambda s, f, r: actions._hit(r(BLESS_QUICK))
                              if _bless_page(s, f, r, level) and _hard_selected(r) else None)
            if offered is None or rt.stopped:
                return None
            if not offered[0]:
                raise Stop(f"关卡「{level.name}」的困难上没有「快速挑战」（也许还没手动打通过），没有挑战，也没有换别的关卡",
                           [offered[1]])
    frame = wait_dialog(rt)
    return None if frame is None or rt.stopped else (energy, frame, level)


def read_dialog(rt, what="「试炼奖励」弹窗", page=BLESS):
    """The dialog's values read the same on two frames: ``(Trial, frame)``, the count, the cost line and the energy all
    read and agreeing (Trial.per). Stop otherwise."""
    def read(screen, _frame, recognize):
        trial = trial_dialog(screen, recognize, page)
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
        reference = rt.diagnostic(f"android_realm_after_commit_{index}", "点了「注入活跃能量」之后认不出的画面（不是奖励层也不是溢出框，没有再点）",
                                  image=frame)
        saved += isinstance(reference, dict) and reference.get("image_status") == "saved"
    return saved


def page_energy(recognize):
    """The page's own energy (PAGE_ENERGY_AREA) as ``(energy, cap)``, or None (not read exactly once there)."""
    return area_energy(frame_rows(recognize) or [], PAGE_ENERGY_AREA)


def area_energy(rows, area):
    """``(energy, cap)`` of the one ENERGY_TEXT row centred inside ``area`` among ``rows`` (frame_rows), else None
    (none, or several that differ: the same value read twice, as 「229/350+」 and 「229/350十」, counts once)."""
    x, y, w, h = area
    found = {read_energy(text) for text, box, _every in rows
             if x <= box[0] + box[2] / 2 < x + w and y <= box[1] + box[3] / 2 < y + h and ENERGY_TEXT.match(text)}
    return found.pop() if len(found) == 1 and None not in found else None


def _overflow_drawing(screen, recognize) -> bool:
    return screen is not None and screen.kind == "unknown" and any(
        row[0] == OVERFLOW_TITLE for row in frame_rows(recognize) or [])


def watch_after(rt, page=BLESS):
    """After the commit: fresh frames within OPEN_WAIT while the 「试炼奖励」 dialog still shows (whole or not read
    whole yet), the overflow dialog's title draws in or the 「恭喜获得」 layer's texts are read but not the whole layer
    (drawing in); the overflow dialog recognised (overflow_dialog): that Overflow; the layer recognised whole
    (mailbox.is_claim_layer): LAYER; anything else, or the time out: None (the frames after the commit are then kept
    as before)."""
    from android import mailbox
    start = time.monotonic()
    while not rt.stopped:
        screen, frame, recognize = pages.screen_now(rt)
        if frame is None:
            return None
        if rt._frame_still_valid(frame):
            found = overflow_dialog(screen, recognize)
            if found is not None:
                return found
            if mailbox.is_claim_layer(screen, recognize):
                return LAYER
            if time.monotonic() - start >= OPEN_WAIT or not (
                    trial_dialog(screen, recognize, page) is not None or trial_partial(screen, recognize)
                    or _overflow_drawing(screen, recognize)
                    or (screen is not None and screen.kind == "unknown" and _layer(recognize))):
                return None
        if not rt.pause(.3):
            return None
    return None


def close_layer(rt, told) -> bool:
    """The 「恭喜获得」 layer after the commit (device 12-10 01:24: five 「额外获得」 rewards and 「点击空白区域继续」),
    closed with one tap at redeem.DISMISS_POINT as the mail claim closes it: both tap frames show the whole layer
    (mailbox.is_claim_layer), nothing read around the point (mailbox.blank_at_point), its pixels plain
    (mailbox.point_plain), no input strip, the account told at the start still holding; never sent twice. A refusing
    tap frame that is an unknown screen with the layer's texts read (whole or not: drawing in, its first frame's point
    not plain yet, a text flickering), the account still holding, is read again on fresh frames within OPEN_WAIT; any
    other screen stops at once."""
    from android import mailbox, redeem

    def accept(screen, recognize):
        return mailbox.is_claim_layer(screen, recognize) and mailbox.blank_at_point(recognize) and told.valid(rt)

    def unsettled(screen, _frame, recognize):
        return screen.kind == "unknown" and _layer(recognize) and told.valid(rt)
    return pages.until_settled(rt, lambda: pages.tap_on_layer(
        rt, "注入活跃能量之后的「恭喜获得」奖励层", accept, redeem.DISMISS_POINT,
        verify=lambda frame: not redeem.strip_open(frame) and mailbox.point_plain(frame)), unsettled, OPEN_WAIT)


def after_layer(rt, told, trial, times, level):
    """After the commit the layer showed: closed (close_layer), then the 祝福闪光幻境 page with ``level`` (the layer
    fading out waited through); the page's energy read the same on two frames must have dropped by what was injected
    (``times`` x the cost per time; up to INJECT_REFILL more for a refill), else Stop (the record kept); then the back
    arrows to the HUD. ``(before, after)`` energies when the HUD is reached, None when the run stopped."""
    if not close_layer(rt, told) or rt.stopped:
        return None
    if wait(rt, "关掉奖励层", lambda s, f, r: _bless_page(s, f, r, level),
            lambda s, f, r: (s is not None and s.kind == "unknown" and _layer(r))
            or (pages.is_exactly(s, BLESS) and not _layer(r))) is None or rt.stopped:
        return None
    read = settled(rt, "祝福闪光幻境上的活跃能量", lambda s, f, r: page_energy(r) if _bless_page(s, f, r, level) else None)
    if read is None or rt.stopped:
        return None
    before, after, spent = trial.energy[0], read[0][0], times * trial.per
    if not before - spent <= after <= before - spent + INJECT_REFILL:
        raise Stop(f"注入之后祝福闪光幻境上的活跃能量是 {after}，不是 {before} 减去 {spent}，没法确认注入了多少；"
                   f"今天的注入记录留着，停在祝福闪光幻境上，请在游戏里看一下", [read[1]])
    if not back_home(rt) or rt.stopped:
        return None
    return before, after


def leave_overflow(rt, record, energy, found, level):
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
    shown = wait(rt, "点了溢出框的「取消」",
                 lambda s, f, r: trial_dialog(s, r) is not None or _bless_page(s, f, r, level),
                 lambda s, f, r: overflow_dialog(s, r) is not None or _overflow_drawing(s, r) or trial_partial(s, r)
                 or (pages.is_exactly(s, BLESS) and not _layer(r)))
    if shown is None or rt.stopped:
        return None
    if trial_dialog(shown[0], shown[2]) is not None and (not tap_cancel(rt, level) or rt.stopped):
        return None
    read = settled(rt, "祝福闪光幻境上的活跃能量",
                   lambda s, f, r: page_energy(r) if _bless_page(s, f, r, level) else None)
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


def spend(rt, told, trial, frame, level) -> bool:
    """The switch on: Max, the count read again, the record, the one commit; then the layer (after_layer: True when
    the HUD is reached), the overflow (leave_overflow) or anything else (the frames kept, the run ended)."""
    per, energy = trial.per, trial.energy[0]
    times = energy // per
    record = SpendRecord(data_root(), told)
    if record.spent_today():
        rt.log(f"{NAME}：今天已经点过一次「注入活跃能量」（之后的画面没有确认过），为免重复，这次没有再注入。")
        return tap_cancel(rt, level) and back_home(rt) and False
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
        if tap_cancel(rt, level) and back_home(rt):
            rt.log(f"{NAME}：点了数量控件之后次数是 {trial.count}，不是按能量算的 {times} 次，没有注入，已取消并回到大世界。本项未完成。")
        return False
    if near_reset(now()):
        if tap_cancel(rt, level) and back_home(rt):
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
        if found == LAYER:
            done = after_layer(rt, told, trial, times, level)
            if done is None or rt.stopped:
                return False
            home = True
            rt.log(f"{NAME}：在关卡「{level.name}」注入了 {times} 次活跃能量（共 {times * per}），活跃能量 {done[0]} → {done[1]}；"
                   f"关掉了「恭喜获得」奖励层，回到了大世界。")
            return True
        if found is not None:
            left = leave_overflow(rt, record, trial.energy, found, level)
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
        rt.log(f"{NAME}：已点了一次「注入活跃能量」（{times} 次，共 {times * per} 活跃能量）。之后出现的不是认得的奖励层或溢出框，"
               f"停在这里，不再点别的，也不返回；{'之后的画面已保存' if saved else '之后的画面没能保存'}。这一轮后面的任务也不再开始"
               f"（游戏停在认不出的画面上）。请在游戏里看一下。本项未完成。")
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
    opened = open_dialog(rt, level_choice(rt))
    if opened is None or rt.stopped:
        return False
    if opened[0] == "low":
        energy = opened[1]
        if not back_home(rt) or rt.stopped:
            return False
        rt.log(f"{NAME}：活跃能量 {energy[0]}/{energy[1]}，不够一次快速挑战（{MIN_ENERGY}），没有挑战。")
        return True
    level = opened[2]
    read = read_dialog(rt)
    if read is None or rt.stopped:
        return False
    trial, frame = read
    if trial.energy[0] < trial.per:
        on = False  # nothing to spend: report and leave
    if not on:
        if not tap_cancel(rt, level) or rt.stopped or not back_home(rt) or rt.stopped:
            return False
        rt.log(f"{NAME}：关卡「{level.name}」，{plan_text(trial)}。「注入活跃能量」默认关闭，这次没有注入，已取消并回到大世界。")
        return True
    if not told.valid(rt):
        raise Stop("开始时认出游戏账号之后焦点变过，没法确认还是同一个账号，没有注入", [frame])
    rt.log(f"{NAME}：关卡「{level.name}」，{plan_text(trial)}。")
    return spend(rt, told, trial, frame, level)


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
