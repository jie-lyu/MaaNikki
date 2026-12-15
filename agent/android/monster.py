"""朝夕心愿's 魔物试炼 step (page track lead 76, 2026-12-11; the maintainer 12-11: 「按照windows版逻辑做」).

Upstream (agent/daily/runtime.py, the wish kind ``monster``; gameplay.Gameplay.realm with maximize=False): when the
day's 朝夕心愿 holds an unfinished 魔物试炼 wish, the default level (MonsterTarget's default Climb, MaaNikki_Monster_Level
「攀越」) is challenged once: 奇想日历 (the energy read first; below 40, MIN_ENERGY["monster"], nothing) -> 幻境挑战 ->
「魔物试炼幻境」 -> the level row -> 快速挑战 -> the quantity box at the game's default quantity -> 确认 -> the reward layer
skipped -> back to the calendar. Android does the same once a game day per account with the switch on
(options.ZHAOXI_MONSTER, off by default) and only when the wish list read today asks for it (wish_scan.wanted, strict:
an unread wish is no reason to spend), or with the dev override (DEV_ENV) for the one run the orchestrator allows.

On the phone (survey 2026-12-11 16:26-16:32, account entry 2) the quick challenge opens the same 「试炼奖励」 dialog as
祝福闪光幻境 (realm.trial_dialog with ``page``): 「消耗40活跃能量，领取奖励1次」, quantity 1, 取消 and 注入活跃能量, no
「N倍」 badge; the level row reads 「挑战幻象贪婪囚鸟·攀越」 and, selected, its heading at the top right; 快速挑战's cost
label 「收取奖励消耗：40」 sits where it sits on 祝福闪光幻境 (realm.quick_cost_row). The game keeps the selection when
the page is left and opens the list scrolled to it.

The tap is sent only when the dialog reads, on both tap frames, quantity exactly COUNT, the cost line exactly COST
活跃能量 for COUNT time(s), and the energy at least COST; the day record is written before it. Anything before that tap
that is not as expected (energy low, the level not shown, the dialog's numbers other than these) is "not done": the
dialog closed by its 取消 when it is open, claim_records.StepNotDone (nothing sent, nothing recorded) so the wish task
walks back by the pages' back arrows (risk 709) and goes on. After the tap: the 「恭喜获得」 layer closed as
realm.close_layer closes it, the page's energy lower by exactly COST on two frames, then the back arrows to the HUD;
anything else keeps its frames and ends the run (realm.end_run).
"""
from __future__ import annotations

import os

from android import actions, claim_records, pages, realm, reward_layer, screen_rows
from android.claim_records import RecordError

PAGE = "魔物试炼幻境"
TITLES = (realm.CALENDAR, realm.HUB, PAGE)
CARD = "MaaNikki_Android_RealmMonsterCard"  # 「魔物试炼幻境」 on 幻境挑战 (left column; the card floats: box jitter)
LEVEL_NODE = "MaaNikki_Android_MonsterLevel"  # the selected level's heading 「挑战幻象贪婪囚鸟·攀越」
ROW = "MaaNikki_Android_MonsterRow"  # the same text as a row of the level list
QUICK = realm.BLESS_QUICK  # 「快速挑战」, at the same place on both realm pages
LEVEL = "挑战幻象贪婪囚鸟·攀越"  # upstream MonsterTarget default Climb (「攀越 | 典雅 1.0焕新」)
COST = 40  # the survey: 「收取奖励消耗：40」 and 「消耗40活跃能量，领取奖励1次」 (upstream MIN_ENERGY["monster"] 40)
COUNT = 1  # upstream maximize=False: the game's default quantity, which read 1
LABELS = {CARD: "魔物试炼幻境", ROW: LEVEL, QUICK: "快速挑战"}
KEY = "monster"
RECORD_NAME = "monster_record.json"
RECORD_BROKEN = ("魔物试炼的安卓记录（数据目录里的 config/android/accounts/<账号>/monster_record.json）读不出或写不进去；"
                 "为免重复挑战，这次没有挑战")
NAME = "朝夕心愿 · 魔物试炼"
# The dev override (the orchestrator 12-11: one real run allowed): set to today's game day (account_state.game_day,
# e.g. 2026-12-11), the step runs with the switch on whatever the wish list says. Today's record still refuses a second
# challenge. Never set by the client or the package.
DEV_ENV = "MAANIKKI_ANDROID_DEV_MONSTER"


class Stop(realm.Stop):
    pass


class NotDone(Exception):
    """Before the commit, nothing sent for it: the step is not done (StepNotDone after it)."""

    def __init__(self, reason, frames=()):
        super().__init__(reason)
        self.frames = list(frames)


STEP_ERRORS = (Stop, realm.Stop, NotDone, pages.FrameMismatch, pages.GuardRefusal, actions.ScreenUnrecognised)


def data_root():
    return realm.data_root()


def sent_inputs():
    return claim_records.sent_inputs()


def dev_forced() -> bool:
    """DEV_ENV set to today's game day."""
    from account_state import game_day
    wanted = os.environ.get(DEV_ENV, "").strip()
    return bool(wanted) and wanted == str(game_day(realm.now()))


class MonsterRecord(claim_records.PendingRecord):
    """The challenge sent for one game account on a game day (KEY): no second one that game day, whether or not it was
    seen to land; an entry of an earlier game day is cleared."""

    def __init__(self, root, binding):
        super().__init__(root, binding, RECORD_NAME, (KEY,), RECORD_BROKEN)

    def done_today(self) -> bool:
        from android.daily import sent_on_earlier_day
        entry = self.load()["pending"].get(KEY)
        if entry is None:
            return False
        if sent_on_earlier_day(entry, realm.now()):
            self.clear(KEY)
            return False
        return True


# ---- the page ----

def level_selected(screen, frame, recognize) -> bool:
    """魔物试炼幻境 (title exactly so) with LEVEL's heading read (LEVEL_NODE), no reward layer, no dialog button."""
    return (pages.is_exactly(screen, PAGE) and actions._hit(recognize(LEVEL_NODE)) and not reward_layer.layer_evidence(recognize)
            and screen_rows.no_dialog_rows(recognize))


def label_guard(node):
    """tap_on_page's ``accept`` for CARD (on 幻境挑战), ROW and QUICK (on 魔物试炼幻境), as realm.label_guard: no reward
    layer; the frame's rows read; no dialog button; the label's own row exactly its text; for QUICK the level's heading
    read; as the guard (GuardRefusal) no REALM_DANGER row within pages.FORBIDDEN_MARGIN of the label but its own (for
    QUICK also its cost label in place)."""
    label = LABELS[node]

    def accept(frame, recognize):
        result = recognize(node)
        if not actions._hit(result) or reward_layer.layer_evidence(recognize):
            return False
        if node == QUICK and not actions._hit(recognize(LEVEL_NODE)):
            return False
        target = actions._box(result)
        rows = screen_rows.frame_rows(recognize)
        if not rows or any(screen_rows.DIALOG_BUTTON.match(row[0]) for row in rows) or screen_rows.in_uid_corner(target):
            return False
        own = [row for row in rows if row[0].replace("・", "·") == label
               and any(screen_rows.same_block(box, target) for box in row[2])]
        if len(own) != 1:
            return False
        cost = realm.quick_cost_row(rows, target) if node == QUICK else None
        word = realm.danger_near(rows, target, own + ([cost] if cost else []))
        if word:
            raise pages.GuardRefusal(pages.GUARD_TAP, frame, word)
        return True
    return accept


def tap_label(rt, page, node):
    unsettled = screen_rows.label_unsettled(page)
    if node == QUICK:
        unsettled = lambda s, f, r, base=unsettled: base(s, f, r) and actions._hit(r(LEVEL_NODE))  # noqa: E731
    return pages.until_settled(rt, lambda: pages.tap_on_page(rt, page, node, accept=label_guard(node), retry=False,
                                                             exact=True), unsettled, realm.OPEN_WAIT)


def select_level(rt) -> bool:
    """LEVEL selected: its heading read on two settled frames; else its row (ROW) tapped when the list shows it, and
    the heading then read. The row not on the list as opened: NotDone (no scrolling: the game opens the list at the
    selected level)."""
    def read(screen, frame, recognize):
        if not pages.is_exactly(screen, PAGE) or reward_layer.layer_evidence(recognize):
            return None
        if actions._hit(recognize(LEVEL_NODE)):
            return "selected"
        return "row" if actions._hit(recognize(ROW)) else "other"
    found = realm.settled(rt, f"魔物试炼幻境上的关卡「{LEVEL}」", read)
    if found is None or rt.stopped:
        return False
    if found[0] == "selected":
        return True
    if found[0] == "other":
        raise NotDone(f"魔物试炼幻境上没有选中「{LEVEL}」，列表里也没看到它（没有滚动列表）", [found[1]])
    if not tap_label(rt, PAGE, ROW) or rt.stopped:
        return False
    return realm.wait(rt, f"选中「{LEVEL}」", level_selected,
                      lambda s, f, r: pages.is_exactly(s, PAGE) and not reward_layer.layer_evidence(r)) is not None


def open_dialog(rt):
    """HUD -> 奇想日历 (energy read) -> 幻境挑战 -> 魔物试炼幻境 -> LEVEL selected -> 快速挑战 -> the dialog. ``("low",
    (energy, cap))`` when the calendar's energy is below COST (nothing tapped past the calendar); ``("open",)`` when the
    dialog shows; None when the run stopped."""
    if not pages.tap_shortcut(rt, "calendar") or rt.stopped:
        return None
    if realm.wait(rt, "打开奇想日历", screen_rows.titled(realm.CALENDAR),
                  lambda s, f, r: s is not None and s.kind == "hud") is None:
        return None
    read = realm.settled(rt, "奇想日历上的活跃能量", lambda s, f, r: realm.node_energy(r, realm.CALENDAR_ENERGY)
                         if pages.is_exactly(s, realm.CALENDAR) else None)
    if read is None:
        return None
    if read[0][0] < COST:
        return "low", read[0]
    for page, node, then in ((realm.CALENDAR, realm.CALENDAR_CARD, realm.HUB), (realm.HUB, CARD, PAGE)):
        guard = realm.label_guard(node) if node == realm.CALENDAR_CARD else label_guard(node)
        if not pages.until_settled(rt, lambda page=page, node=node, guard=guard: pages.tap_on_page(
                rt, page, node, accept=guard, retry=False, exact=True), screen_rows.label_unsettled(page),
                realm.OPEN_WAIT) or rt.stopped:
            return None
        if realm.wait(rt, f"打开{then}", screen_rows.titled(then), screen_rows.titled(page)) is None:
            return None
    if not select_level(rt) or rt.stopped:
        return None
    if not tap_label(rt, PAGE, QUICK) or rt.stopped:
        return None
    frame = realm.wait_dialog(rt, PAGE)
    return None if frame is None or rt.stopped else ("open",)


def fits(trial) -> bool:
    """The dialog's numbers the one challenge is sent on: quantity COUNT, the cost line COST for COUNT time(s), the
    energy read and at least COST."""
    # Trial.per is set only when the cost line's times equal the quantity and its energy divides by them.
    return (trial.count == COUNT and trial.per == COST
            and trial.energy is not None and trial.energy[0] >= COST * COUNT)


def cancel(rt) -> bool:
    return realm.tap_cancel(rt, None, PAGE, level_selected)


def back_home(rt) -> bool:
    """The back arrows of 魔物试炼幻境, 幻境挑战 and 奇想日历 to the HUD (one attempt per arrow, any other page stops)."""
    stopped_on = []
    if pages.to_hud(rt, 4, single=True, accept=lambda title, _f, _r: pages.title_is(title, TITLES),
                    rejected=lambda frame, reason: stopped_on.append((frame, reason))):
        return True
    if stopped_on and not rt.stopped:
        raise Stop(f"返回大世界时停下了：{stopped_on[0][1]}", [stopped_on[0][0]])
    return False


def after_layer(rt, binding, trial):
    """After the commit the layer showed: closed (realm.close_layer), then 魔物试炼幻境 with LEVEL; its energy read the
    same on two frames must be the dialog's minus exactly COST, else Stop (the record kept); then the back arrows.
    ``(before, after)`` when the HUD is reached, None when the run stopped."""
    if not realm.close_layer(rt, binding) or rt.stopped:
        return None
    if realm.wait(rt, "关掉奖励层", level_selected,
                  lambda s, f, r: (s is not None and s.kind == "unknown" and reward_layer.layer_evidence(r))
                  or (pages.is_exactly(s, PAGE) and not reward_layer.layer_evidence(r))) is None or rt.stopped:
        return None
    read = realm.settled(rt, "魔物试炼幻境上的活跃能量",
                         lambda s, f, r: realm.page_energy(r) if level_selected(s, f, r) else None)
    if read is None or rt.stopped:
        return None
    before, after = trial.energy[0], read[0][0]
    if after != before - COST:
        raise Stop(f"挑战之后魔物试炼幻境上的活跃能量是 {after}，不是 {before} 减去 {COST}，没法确认挑战了几次；"
                   "今天的记录留着，停在魔物试炼幻境上，请在游戏里看一下", [read[1]])
    if not back_home(rt) or rt.stopped:
        return None
    return before, after


def challenge(rt, binding) -> bool:
    """The step from the HUD (daily.optional_step). True when it is done or skipped by today's record (the HUD
    reached); False when the run stopped; StepNotDone before the commit (nothing sent, nothing recorded); Stop after
    it (the record kept)."""
    record = MonsterRecord(data_root(), binding)
    if record.done_today():
        rt.log(f"{NAME}：今天已经挑战过一次「{LEVEL}」（记录在数据目录里），为免重复，这次没有打开幻境。")
        return True
    try:
        opened = open_dialog(rt)
        if opened is None or rt.stopped:
            return False
        if opened[0] == "low":
            energy = opened[1]
            raise NotDone(f"活跃能量 {energy[0]}/{energy[1]}，不够挑战一次（{COST}）")
        read = realm.read_dialog(rt, page=PAGE)
        if read is None or rt.stopped:
            return False
        trial, frame = read
        if not fits(trial):
            if not cancel(rt) or rt.stopped:
                return False
            raise NotDone(f"「试炼奖励」弹窗读到数量 {trial.count}、消耗 {trial.cost} 活跃能量领取 {trial.times_line} 次、"
                          f"活跃能量 {trial.energy[0]}/{trial.energy[1]}，不是勘察时的数量 {COUNT}、{COST} 活跃能量（或能量不够），"
                          "已取消", [frame])
        if realm.near_reset(realm.now()):
            if not cancel(rt) or rt.stopped:
                return False
            raise NotDone(f"离游戏每天 4 点的刷新不到 {realm.SPEND_MARGIN.seconds // 60} 分钟，为免记录算到前一天，已取消")
        if not binding.valid(rt):
            raise Stop("开始时认出游戏账号之后焦点变过，没法确认还是同一个账号，没有挑战", [frame])
    except STEP_ERRORS as error:
        raise claim_records.StepNotDone(error) from error
    rt.log(f"{NAME}：关卡「{LEVEL}」，「试炼奖励」弹窗：数量 {trial.count}，消耗 {trial.cost} 活跃能量，"
           f"活跃能量 {trial.energy[0]}/{trial.energy[1]}；点一次「注入活跃能量」。")
    from account_state import game_day
    day = game_day(realm.now())
    record.mark(KEY)  # before the tap: a record that cannot be written sends nothing
    start = sent_inputs()
    sent = False
    try:
        try:
            sent = bool(realm.tap_commit(rt, binding, trial.order(), day, page=PAGE, fits=fits))
        finally:
            now = sent_inputs()
            if not sent:
                if realm.provably_unsent(start, now):
                    claim_records.take_back_if_unsent(start, now, lambda: record.clear(KEY))
                else:
                    realm.end_run(rt)  # the tap may have gone out: no later task starts from what follows it
    except STEP_ERRORS as error:
        if claim_records.not_recorded(start, now, record, KEY):
            raise claim_records.StepNotDone(error) from error
        raise
    if not sent:
        return False
    home = False
    try:
        if rt.stopped:
            return False
        found = realm.watch_after(rt, PAGE)
        if rt.stopped:
            return False
        if found == realm.LAYER:
            done = after_layer(rt, binding, trial)
            if done is None or rt.stopped:
                return False
            home = True
            rt.log(f"{NAME}：挑战了「{LEVEL}」一次（{COST} 活跃能量），活跃能量 {done[0]} → {done[1]}；"
                   "关掉了「恭喜获得」奖励层，回到了大世界。")
            return True
        saved = realm.keep_after(rt)
        raise Stop(f"点了一次「注入活跃能量」之后出现的不是认得的奖励层，停在这里，不再点别的，也不返回；"
                   f"{'之后的画面已保存' if saved else '之后的画面没能保存'}；今天的记录留着")
    finally:
        if not home:
            realm.end_run(rt)


def run_step(rt, binding) -> bool:
    """daily's wrapper: the step with RecordError (nothing sent) as a Stop."""
    try:
        return bool(challenge(rt, binding)) and not rt.stopped
    except RecordError as error:
        raise Stop(str(error)) from None
