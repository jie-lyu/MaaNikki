"""Android entry MaaNikki_AndroidCrystalRoute: the day's 星海 crystals on the phone client, end to end (walking lead 54,
the orchestrator's decision 3 of 2026-12-10; the user's entry is 「星光结晶（预览）」, see below).

The run (Run.run): the game account told from the HUD (android.account.identify, nothing sent; an account that cannot be
told stops here) -> the route choice of android.crystal_scan.Scan.choose(product=True): the 星海 card read (星之魄 3/3:
"already collected", reported, nothing else done; from another region of an open-world map the map is switched to 星海
first and, unless 3/3, the character teleported from that map straight to 无界枢纽: the travel, risk 549, Scan.starsea_map); the day's first bell press at 无界枢纽 when the card reads not rung
(a teleport there first; the cinematic waited out; the card must then read rung); a teleport to 星梦群屿·主岛, the map
at its smallest zoom, ONE further press there, the markers read on the map frames until they fade (no drag, except
toward route points the view does not show), the card read again, the route chosen (crystal_markers) -> routes 2 and 3
only (WALKED_ROUTES: the others have floats longer than the walker's bound; reported, not walked) -> a teleport to the
route's start (none for route 3, whose start is the scan's point where the character already stands) -> the route
walked with its floats and the bounded resume (android.route_resume) -> the card read again and the difference
reported -> a teleport back to 无界枢纽. Any stop during the choice closes the map when the map page is what shows
(Run.close_map); a stop screen, another page or a user stop gets no tap. The dev option ``route=N`` (DEV_ROUTES) skips
the bell and the markers: the card read for the count, then the route's start, the walk, the card, the hub.

Nothing on the route is a prompt to tap: the crystals and dust are collected by walking through them (as on PC,
navigation.daily_route: crystal routes complete by traversal). The bell presses: the game day's first one, and the
crystals task's further presses (EXTRA_PER_RUN a run, EXTRA_PER_DAY a game day, one per scan view; the zoomed scan
has one view, so one).

The bell record (BellRecord): per game account, config/android/accounts/<key>/bell_attempts.json in the data directory
(android.account.record_path), keyed by the game day (account_state.game_day: 04:00 UTC+8). The record of the data
directory kept before that split (config/android/bell_attempts.json) belongs to an unknown account and is not read. It
is written right before the press is handed to the device path and removed only when the device input count
(DeviceInputState.inputs, counted right before a touch's first contact goes down) shows that nothing went down; a press
that may have gone down stays recorded, whatever it raised. The card, the record's key and the press belong to one game
day: the card's from its own captures' times (Teleport.card), no press within RESET_WINDOW_MIN of the 04:00 reset
(inclusive) or once the day changed, and the press's deadline capped at the next window's start. A record dated after
the current game day is refused, never pruned.

The user's task is the page track's client entry MaaNikki_Android_Crystals (「星光结晶（预览）」, selectable on its own,
not in the preset; page lead 57, 12-10), which calls run(rt, {"kind": KIND}) without any dev option. This entry,
MaaNikki_AndroidCrystalRoute, stays a development entry gated like MaaNikki_AndroidWalkProbe: its pipeline node exists
only in resource_android/pipeline/android_crystal_route.json; the agent refuses it unless scripts/android/runner.py
names it in MAANIKKI_ANDROID_DEV_ENTRIES; nikki.android.crystal_route runs it only when both the task entry and the
parameter's kind say so. Every walk step's
frame and numbers go to DATA_ROOT/logs/android/android_route/<time>/ (walk.jsonl).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import time

from android import actions, pages
from android.move import BELL_RADIUS_PX, END_UNCONFIRMED
from android.teleport import HUD_BELL, STARSEA, STARSEA_MAP, Stop, Teleport, announce, guard, say, stopping

ENTRY = "MaaNikki_AndroidCrystalRoute"
KIND = "android_crystal_route"
ROUTE = "xinghai_crystal_{number}"
MAP_ID = "starsea"
HUB = "无界枢纽"
WALKED_ROUTES = (2, 3)  # decision 3: the routes walked; the others' floats exceed the walker's bound (reported only)
# The dev option route=N: the walked routes and route 5, being opened (the orchestrator 12-10 09:5x: in stretches,
# then whole; it joins WALKED_ROUTES once it has run whole on the device).
DEV_ROUTES = (1, 2, 3, 5)  # 1: the orchestrator 12-10 13:3x (its ground float 36 -> 37 up to 3.9 s), in stretches first
# The text for the user (the orchestrator's decision 5 of 2026-12-10; Chinese, plain).
NOTICE = (
    "星光结晶（预览）：这是预览版，在安卓模拟器上收每天星海的星光结晶。它会做这些事："
    "打开地图看星海的卡片（角色不在星海时先把地图切换到星海，这一步不移动角色），"
    "星之魄已经 3/3 就说明今天已经收完，什么都不做，角色留在原地；"
    "没收完而角色不在星海时，从地图上直接传送到星海的无界枢纽（家园、室内、副本、剧情里不能传送，任务会停下请你先回到大世界）；"
    "今天还没有召唤摇铃时，先传送到无界枢纽长按铃铛约 4 秒（当天第一次摇铃），等动画结束；"
    "然后传送到星梦群屿·主岛，把地图缩到最小，再摇一次铃，读地图上出现的结晶标记，选出结晶所在的路线。"
    "现在只走 2 号和 3 号路线；选到别的路线（漂浮跳太长）时会告诉你是哪条，不走。"
    "走路线时经过的星光结晶和星光微尘会自动拾取；不点任何提示、对话、面板或任务追踪。"
    "摇铃次数：当天第一次摇铃之外，每次运行通常再摇 1 次，最多 3 次，同一个游戏日最多 3 次；每日 4 点重置前后 10 分钟内不摇铃。"
    "走完再看一次卡片，报告这次收到多少，然后传送回无界枢纽，角色停在无界枢纽。"
)
STOP_NOTE = (
    "中途停下时：拾取提示、晶树通知一类很快会过去的画面，任务会自己等一会儿、确认位置后从路线上最近的点接着走，"
    "这类画面每次运行最多接着走 5 次；机器太忙、判断用时太长时也会接着走，这一类另算，每次运行最多 8 次；结束时会列出每次的原因；"
    "对话、剧情、认不出的画面、重复登录或断线的提示、账号或游戏变了、"
    "位置对不上、被挡住走不动时，任务马上停下，什么都不点，角色留在停下的地方（可能不在无界枢纽）。"
    "停下以后请把任务日志里停下的原因那几行发给我们；截图只发数据目录 logs/android/on_error/ 里这次的截图，"
    "不要用「导出日志」；截图左下角有你的 UID，发截图前请先遮住。"
)
# A run stopped after the bell press but before its result was read: what the user can do (the coordinator's note).
BELL_NOTE = ("如果按铃之后、读到结果之前任务停了：当天的记录会阻止再按一次；可以手动打开星海地图看卡片，"
             "仍显示尚未召唤摇铃就手动摇一次铃；如果铃其实已经响过，不会有任何损失。"
             "按铃记录按游戏账号分开：开始时要在大世界左下角分开截的两张图上读出同样的 UID；"
             "两次读不出或读到的不一样时，任务在打开地图之前就停下，不传送、不按铃；"
             "按铃之前还会在大世界上再读一次 UID，不是同一个账号就不按。")
BELL_POINT = (616, 612)  # the bell button's centre on every saved HUD frame (template hit at (616,613))
BELL_S = 4.0
AT_POINT_U = 15.0  # the first minimap fix after a teleport lies this close to the point (the walker's own trust aside)
AFTER_BELL_WAIT = 15.0
WALK_READ = ("arrived", END_UNCONFIRMED, "blocked", "timeout", "lost")  # outcomes after which the map may still be opened to read
RECORD_NAME = "bell_attempts.json"  # per game account: account.record_path
LEGACY_RECORD_FILE = ("config", "android", "bell_attempts.json")  # before the per-account split: never read
RECORD_STATES = frozenset({"pressing", "pressed", "interrupted"})
RESET_MINUTE = 4 * 60  # the daily reset, 04:00 UTC+8 (account_state.game_day)
RESET_WINDOW_MIN = 10  # no press from 03:50 to 04:10
MANUAL = "今天已经尝试过按铃（有当天的记录），没有再按；请手动打开星海地图看卡片，仍显示尚未召唤摇铃就手动摇一次铃"
RECORD_BROKEN = "安卓按铃记录读不出或写不进去，没有按铃"
RECORD_FUTURE = ("安卓按铃记录里有比今天还晚的日期（系统时间可能被调回过，或记录文件是从别处恢复的），没有按铃；"
                 "请确认后删除数据目录里这个账号的 config/android/accounts/<账号>/bell_attempts.json")
RECORD_KEEP = 14  # days kept (the day being reserved always among them)
# The crystals task's further bell presses (orchestrator 2026-12-07 14:3x, approving lead 36's plan): beyond the game
# day's first press, only inside the crystals task, only at the hub on a clean HUD frame with the bell's template, only
# when the map card reads "rung" and 星之魄 is under 3; each recorded (with the count) before it is handed over and taken
# back only when it provably did not go out; at most one per map view, EXTRA_PER_RUN per run and EXTRA_PER_DAY per game
# day for one account; beyond that the task stops and asks the player to look. The once-a-day limit before it was a
# development guardrail of the orchestrator's, not the game's.
EXTRA_PER_DAY = 3
EXTRA_PER_RUN = 3
EXTRA_LIMIT = ("今天这个账号已经为结晶任务多按过 {count} 次铃（每个游戏日最多 {limit} 次），没有再按；"
               "请手动打开星海地图看看结晶标记")
UNIDENTIFIED = "认不出现在登录的是哪个游戏账号"


def checkpoint(name: str) -> dict:
    """The 星海 record of ``name`` in resource/navigation/checkpoints.json."""
    from android.paths import RESOURCE_ROOT
    from navigation.models import NavigationError
    data = json.loads((RESOURCE_ROOT / "resource" / "navigation" / "checkpoints.json").read_text(encoding="utf-8"))
    for record in data["maps"][MAP_ID]:
        if record.get("name") == name:
            return record
    raise NavigationError(f"传送点资料里没有「{name}」。")


def record_key(day) -> str:
    """The key of a bell attempt in one account's record: the game day (the account is the record's folder). Keys
    sort in day order (ISO dates; BellRecord compares them for pruning and future-dated entries)."""
    return str(day)


class RecordError(Exception):
    """The bell record cannot be read or written: nothing is pressed."""


class BellRecord:
    """The bell attempts of one game account (``key``: android.account), by game day (see the module's
    docstring)."""

    def __init__(self, root, key):
        from android.account import record_path
        self.key = key
        try:
            self.path = record_path(root, key, RECORD_NAME)
        except ValueError as error:
            raise RecordError(RECORD_BROKEN) from error

    def load(self) -> dict:
        if not self.path.is_file():
            return {"schema_version": 1, "scope": "android_game_account", "account": self.key, "attempts": {},
                    "extra": {}}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as error:
            raise RecordError(RECORD_BROKEN) from error
        attempts = data.get("attempts") if isinstance(data, dict) else None
        if not isinstance(attempts, dict) or any(not isinstance(v, dict) or v.get("state") not in RECORD_STATES
                                                 for v in attempts.values()) or data.get("account") != self.key:
            raise RecordError(RECORD_BROKEN)
        extra = data.setdefault("extra", {})  # the crystals task's further presses, by game day (EXTRA_PER_DAY)
        if not isinstance(extra, dict) or any(
                not isinstance(v, list) or any(not isinstance(e, dict) or e.get("state") not in RECORD_STATES
                                               for e in v) for v in extra.values()):
            raise RecordError(RECORD_BROKEN)
        return data

    @staticmethod
    def _current(attempts, day) -> dict:
        """``attempts`` when none is dated after game day ``day`` (the card's: the current game day); otherwise
        RecordError (RECORD_FUTURE): a clock set back or a journal restored from elsewhere is refused, never pruned
        (route review round 3, finding 8)."""
        if any(key > record_key(day) for key in attempts):
            raise RecordError(RECORD_FUTURE)
        return attempts

    def attempt(self, day) -> dict | None:
        data = self.load()
        self._current(data["extra"], day)
        return self._current(data["attempts"], day).get(record_key(day))

    def extras(self, day) -> int:
        """How many further presses (the crystals task's, EXTRA_PER_DAY) game day ``day`` has recorded."""
        data = self.load()
        self._current(data["attempts"], day)
        return len(self._current(data["extra"], day).get(record_key(day), []))

    def _write(self, day, change, section="attempts"):
        from android.device import exclusive_file_lock
        from file_io import write_json
        try:
            with exclusive_file_lock(self.path.with_name("bell_attempts.lock")):
                data = self.load()
                for name in ("attempts", "extra"):
                    self._current(data[name], day)
                entries = data[section]
                change(entries)
                # RECORD_KEEP days (two weeks are plenty); the day being written is never pruned
                keep = set(sorted(entries)[-RECORD_KEEP:]) | ({record_key(day)} & set(entries))
                data[section] = {key: entries[key] for key in sorted(keep)}
                write_json(self.path, data)
        except OSError as error:
            raise RecordError(RECORD_BROKEN) from error

    def mark(self, day, state):
        if state not in RECORD_STATES:
            raise ValueError(state)
        self._write(day, lambda attempts: attempts.__setitem__(record_key(day), {
            "state": state, "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}))

    def clear(self, day):
        self._write(day, lambda attempts: attempts.pop(record_key(day), None))

    def add_extra(self, day, limit=EXTRA_PER_DAY):
        """Reserve one further press for game day ``day`` ("pressing"), refused (RecordError, nothing pressed) once the
        day holds ``limit`` of them; returns the count with this one."""
        counted = []

        def change(extra):
            entries = extra.setdefault(record_key(day), [])
            if len(entries) >= limit:
                raise RecordError(EXTRA_LIMIT.format(count=len(entries), limit=limit))
            entries.append({"state": "pressing", "at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
            counted.append(len(entries))
        self._write(day, change, "extra")
        return counted[0]

    def mark_extra(self, day, state):
        """The last further press of game day ``day`` settled as ``state`` (it may have gone down: never removed)."""
        if state not in RECORD_STATES:
            raise ValueError(state)

        def change(extra):
            entries = extra.get(record_key(day)) or []
            if not entries:
                raise RecordError(RECORD_BROKEN)
            entries[-1] = {**entries[-1], "state": state}
        self._write(day, change, "extra")

    def clear_extra(self, day):
        """The last further press of game day ``day`` taken back: only when it provably did not go out."""
        def change(extra):
            entries = extra.get(record_key(day)) or []
            if entries:
                entries.pop()
            if not entries:
                extra.pop(record_key(day), None)
        self._write(day, change, "extra")


def at_point(reader, frame, record, within=AT_POINT_U) -> bool:
    """The minimap fix on ``frame`` (hinted with the point ``record``) is trusted, no ridge reading, and within
    ``within`` of it (AT_POINT_U: Run.at_point; the dev look's already-there check uses its own, android.teleport_look)."""
    point = (float(record["x"]), float(record["y"]))
    if not reader.present(frame):
        return False
    fix = reader.fix(frame, point, 40.0)
    return bool(fix.reliable) and getattr(fix, "ridge", None) is None and math.dist((fix.x, fix.y), point) <= within


class Run:
    def __init__(self, rt, *, reader=None, world=None, io=None, record=None, accounts=None):
        self.rt = rt
        self.map = Teleport(rt, world, io=io, reader=reader, now=lambda: now_utc())
        self._record = record
        if accounts is None:
            from android import account as accounts
        self.accounts = accounts  # identify, confirm, Unidentified, refusal (android.account; tests: a stand-in)
        self.binding = None  # the account told at the start, renewed by each confirmation
        # further presses a game day: EXTRA_PER_DAY; only the dev route-choice sessions raise it (crystal_scan,
        # DEV_EXTRA_PER_DAY: the orchestrator's development allowance of 12-08 19:1x)
        self.extra_per_day = EXTRA_PER_DAY

    @property
    def reader(self):
        return self.map.reader

    @property
    def io(self):
        return self.map.io

    @property
    def record(self) -> BellRecord:
        """The bell record of the account told at the start; RecordError without one (nothing is pressed)."""
        if self.binding is None:
            raise RecordError(UNIDENTIFIED)
        if self._record is None:
            from android.paths import DATA_ROOT
            self._record = BellRecord(DATA_ROOT, self.binding.key)
        if self._record.key != self.binding.key:
            raise RecordError(RECORD_BROKEN)
        return self._record

    def identify_account(self) -> bool:
        """The account from the HUD at the start (android.account.identify; nothing sent), before anything else
        is done: an account that cannot be told stops the run there, whatever the card would say (Stop). False when
        the run stopped."""
        try:
            binding = self.accounts.identify(self.rt)
        except self.accounts.Unidentified as error:
            raise Stop(f"{self.accounts.refusal(error)}，不知道是哪个账号的按铃记录，没有开始", error.frames) from None
        if binding is None:
            return False
        self.binding = binding
        from android import far_bar
        far_bar.set_account(self.rt, binding.key)  # the far-bar record is this account's
        return True

    def confirm_account(self) -> bool:
        """The account told at the start confirmed on a fresh HUD (one read equal to its key) right before its record
        decides whether to reserve and press (android.account.confirm); Stop when it is not that account or
        cannot be read, False when the run stopped."""
        try:
            binding = self.accounts.confirm(self.rt, self.binding)
        except self.accounts.Unidentified as error:
            raise Stop(f"{self.accounts.refusal(error)}，没有按铃", error.frames) from None
        if binding is None:
            return False
        self.binding = binding
        from android import far_bar
        far_bar.set_account(self.rt, binding.key)  # the far-bar record is this account's
        return True

    # -- the bell --

    def at_point(self, obs, record) -> bool:
        """The minimap fix on ``obs`` (hinted with the point) is trusted, no ridge reading, and within AT_POINT_U of
        it."""
        return at_point(self.reader, obs.frame, record)

    def bell_target(self, hub):
        """locate for hud_pair: at the hub (minimap fix), the bell button recognised where it belongs, guarded."""
        def locate(obs):
            if not self.at_point(obs, hub):
                raise Stop(f"小地图上的位置不在{hub.get('name') or HUB}，没有按铃", [obs.frame])
            recognize = self.rt._recognizer_on(obs.frame)
            result = recognize(HUD_BELL)
            if not actions._hit(result):
                raise Stop("大世界上没有认出铃铛按钮，没有按铃", [obs.frame])
            box = actions._box(result)
            if not actions._near(box, BELL_POINT):  # actions.CONFIRM_TOLERANCE (8 px) on each axis
                raise Stop("铃铛按钮不在平常的位置，没有按铃", [obs.frame])
            from android import walk_hud  # the 2026-12-07 screen rule: the bell itself exposed for its press
            if walk_hud.BELL in walk_hud.missing(obs.frame, bell=True):
                raise Stop("铃铛按钮没有完整露出，没有按铃", [obs.frame])
            guard(recognize, box, obs.frame)
            return box
        return locate

    def ring(self, hub, day, *, extra=False) -> bool:
        """One bell press for game day ``day`` (the day the not-rung card was read on), decided on a HUD frame at the
        hub by the walker's first-frame rule and confirmed on the next by its later-frame rule (hud_pair); the gesture
        carries the confirming frame, the latest capture, and its expiry. Refused within RESET_WINDOW_MIN of the
        04:00 reset (inclusive, at full precision) or once the game day is no longer ``day``, and the press must go
        down before the next exclusion window starts (its not_after is capped there; gesture.perform checks it right
        before contact-down). The decision pair starts again when either frame's focus mark is no longer valid. The
        attempt is recorded before the press is handed
        over and removed only when the device input count (DeviceInputState.inputs, counted right before a touch's
        first contact goes down) shows that nothing went down: an expired decision or a focus change then decides
        again, a stop seen before contact-down ends without a record. Anything that may have gone down keeps the
        record ("pressing" when it raised, "interrupted" when cut short). Never a second press.

        ``extra`` (the crystals task's further press, EXTRA_PER_DAY): the same path, recorded in the record's count of
        further presses instead (BellRecord.add_extra / mark_extra / clear_extra), refused once the game day holds
        EXTRA_PER_DAY of them; the caller has read the card "rung" with 星之魄 under 3. ``bell_lift``: the clock
        (time.monotonic) right after the press returned (its lift confirmed by the device), None before."""
        from android.device import device_input
        from android import gesture, touch_point
        from android.move import MAX_DECISION_AGE_S
        from android.session import ForegroundChanged
        same_day(day)
        record = self.record
        reserve = (lambda: record.add_extra(day, limit=self.extra_per_day)) if extra else (lambda: record.mark(day, "pressing"))
        unreserve = (lambda: record.clear_extra(day)) if extra else (lambda: record.clear(day))
        settle = (lambda state: record.mark_extra(day, state)) if extra else (lambda state: record.mark(day, state))
        self.bell_lift = None
        for _attempt in range(self.rt.TOUCH_KEY_ATTEMPTS):
            # The account confirmed on a fresh HUD before its record decides (again after any focus change below).
            if not self.confirm_account():
                return False
            if extra:
                count = self.record.extras(day)
                if count >= self.extra_per_day:
                    raise Stop(EXTRA_LIMIT.format(count=count, limit=self.extra_per_day), [])
            elif self.record.attempt(day) is not None:
                raise Stop(MANUAL, [])
            pair = self.map.hud_pair("按铃", self.bell_target(hub), STARSEA_MAP, (BELL_POINT, BELL_RADIUS_PX),
                                     contact="bell")
            if pair is None:
                return False
            first, second, box = pair
            if not (self.rt._frame_still_valid(first.frame) and self.rt._frame_still_valid(second.frame)
                    and self.binding.valid(self.rt)):
                continue  # a focus change voided the pair or the account's confirmation (route r3 finding 7)
            clock = time.monotonic()
            window = same_day(day, [second.frame])  # seconds until the next exclusion window starts
            not_after = min(second.at + MAX_DECISION_AGE_S, clock + window)
            before = device_input().inputs
            reserve()  # raises when it cannot be written (or a further press is over the limit): nothing pressed
            try:
                sent = gesture.bell_step(self.rt, second.frame, touch_point(box), BELL_S, not_after=not_after)
            except gesture.DecisionExpired:  # raised before anything was posted (the dispatch's last check, or
                unreserve()        # gesture.perform right before the first down): definitely unsent
                continue
            except ForegroundChanged:
                if device_input().inputs != before:  # not raised before contact-down after all: keep the record
                    raise
                unreserve()
                continue
            except BaseException:
                if device_input().inputs == before:  # refused before anything went down
                    unreserve()
                raise
            if device_input().inputs == before:  # stopped before contact-down: nothing pressed, nothing recorded
                unreserve()
                return False
            self.bell_lift = time.monotonic()
            settle("pressed" if sent else "interrupted")
            if sent:
                say(self.rt, "已长按铃铛约 4 秒。")
            return bool(sent)
        raise Stop(f"连续 {self.rt.TOUCH_KEY_ATTEMPTS} 次判断用时太长，没有按铃", [])

    # -- the run --

    def card(self):
        return self.map.card()

    def open_card(self, map_id):
        """The map opened from the open world on ``map_id`` (None at the start: the map is not known yet) with its
        first frame carried into the region step, and the 星海 card read."""
        entry = self.map.open_map(map_id)
        if entry is None or not self.map.region(STARSEA, entry):
            return None
        return self.card()

    def run(self, dev_route=None) -> bool:
        """The crystals task (the module's docstring); ``dev_route`` (DEV_ROUTES): the bell and the markers skipped. True
        when the card read 星之魄 3/3 at the start ("already collected"), or when the chosen route was walked to its
        end, both counts were read and the character is back at the hub."""
        from android import crystal_markers as cm
        from android import crystal_scan
        from android.paths import android_output_dir
        hub = checkpoint(HUB)
        if not self.identify_account():
            return False
        scan = crystal_scan.Scan(self.rt, android_output_dir("android_scan", datetime.now().strftime("%Y%m%d-%H%M%S")),
                                 run=self)
        scan.refuse_on_map()  # a start on the map page: stopped with nothing tapped (before close_map can apply)
        try:
            number = self.choose(scan, dev_route)
        except BaseException:
            self.close_map()
            raise
        if number is None or stopping(self.rt):
            self.close_map()
            return False
        if number == cm.ALREADY:
            rung = getattr(self, "bell_lift", None) is not None  # the day's first press went out in this run
            announce(self.rt, "今天的星光结晶已经收完（星之魄 3/3），" + ("按过今天第一次铃，没有走路线。" if rung
                                                                    else "没有摇铃，也没有走路线。"))
            return not stopping(self.rt)
        before = crystal_count(scan.last_card)
        if number not in WALKED_ROUTES if dev_route is None else number not in DEV_ROUTES:
            walked = " 号和 ".join(map(str, WALKED_ROUTES))
            announce(self.rt, f"选到的是 {number} 号路线：这条路线有比现在能走的更长的漂浮跳，预览版只走 {walked} 号路线，"
                              "这次没有走。")
            self.back_to_hub(hub)
            return False
        route = load_crystal_route(number)
        start = checkpoint((route.document.get("teleport") or {}).get("name", ""))
        if dev_route is None and start["name"] == cm.SCAN_POINT:
            hint = (float(start["x"]), float(start["y"]))  # the scan left the character there (its minimap checked)
        elif self.already_at(start):
            hint = (float(start["x"]), float(start["y"]))
            announce(self.rt, f"角色已经在{start['name']}，没有传送。")
        else:
            hint = self.map.transport(start)
            if hint is None:
                return False
        walked = self.walk(route, hint)
        if stopping(self.rt):
            return False
        after_card = self.read_after(walked.result)
        if stopping(self.rt):  # checked again after the blocking reads and writes, before anything is reported
            return False
        after = crystal_count(after_card)
        self.report(before, after, after_card)
        if after_card is None:
            return False
        # the route's end not confirmed (move.END_UNCONFIRMED, the orchestrator 12-10 08:4x): the card decides, no
        # re-walk; 星之魄 3/3 is a success with the note, anything less is reported as it is
        unconfirmed = walked.result.outcome == END_UNCONFIRMED
        complete = unconfirmed and souls_of(after_card) == 3
        if unconfirmed:
            announce(self.rt, "终点位置未确认：" + ("卡片上星之魄 3/3，算作完成。" if complete
                                               else "按上面卡片的数量报告，没有重走。"))
        if self.back_to_hub(hub) is None or stopping(self.rt):
            return False
        return (walked.ok or complete) and before is not None and after is not None

    def choose(self, scan, dev_route):
        """The route number to walk, crystal_markers.ALREADY when the card read 星之魄 3/3, or None when the run
        stopped or no route was chosen (the scan reported why). The map is left open only by a stop (Run.run closes
        it)."""
        from android import crystal_markers as cm
        if dev_route is not None:
            card = scan.read_card()
            if card is None:
                return None
            scan.report_card(card)
            if self.map.leave() is None:
                return None
            say(self.rt, f"（开发用）不摇铃、不读标记，直接走 {dev_route} 号路线。")
            return dev_route
        if not scan.choose(product=True):
            return None  # stopped (a 3/3 card whose map was not left included: Run.run closes it)
        kind, chosen = scan.outcome or (None, None)
        if kind == cm.ALREADY:
            return cm.ALREADY
        return chosen

    def already_at(self, point) -> bool:
        """The open world shows and a confident minimap fix (trusted, no ridge reading) puts the character within
        AT_POINT_U of ``point``: its teleport is skipped, nothing sent (the orchestrator 12-10 07:5x). Standing there,
        the character's own arrow marker covers the point's pillar icon on the map, which opens centred on it (12-10
        07:41: the 无界枢纽 pillar under the arrow scored 0.53 against 0.94 on frames without it), so the teleport
        would stop on "icon not as expected" anyway."""
        look = self.map.capture()
        return look is not None and look.state == "hud" and self.at_point(look, point)

    def back_to_hub(self, hub):
        """Back to the hub at the end of a run: skipped when already_at(hub); otherwise Teleport.transport. Returns a
        position, None when the run stopped."""
        if self.already_at(hub):
            announce(self.rt, "角色已经在无界枢纽，没有再传送。")
            return float(hub["x"]), float(hub["y"])
        if self.map.transport(hub) is None:
            return None
        announce(self.rt, "已传送回无界枢纽。")
        return float(hub["x"]), float(hub["y"])

    def close_map(self):
        """After a stop of the choice: the map left by its back arrow when the map page is what shows (Teleport.leave,
        its own rules); a stop screen, any other page or a user stop gets nothing."""
        if stopping(self.rt):
            return
        try:
            look = self.map.capture()
            if look is not None and look.state == "map":
                self.map.leave(map_unknown_ok=True)
        except Exception as error:  # the stop being reported stays the one that counts
            self.rt.log(f"停下以后关地图没有成功：{error}", detail=True)

    def walk(self, route, hint):
        """The route walked from ``hint`` with the bounded resume (android.route_resume); every step's frame and
        numbers in DATA_ROOT/logs/android/android_route/<time>/walk.jsonl. Returns the RouteWalk."""
        from android import route_resume
        from android.move import route_goals
        from android.paths import android_output_dir
        from android.walk_diagnostics import DiagnosticIo
        number = route.id.rsplit("_", 1)[-1]
        folder = android_output_dir("android_route", datetime.now().strftime("%Y%m%d-%H%M%S"))
        io = DiagnosticIo(self.rt, folder)
        io.record("start", {"route": route.id, "hint": list(hint), "start_radius": route.start_radius,
                            "timeout": route.timeout}, None)
        walked = route_resume.walk(io, self.reader, route_goals(route), hint, route.timeout,
                                   start_radius=route.start_radius, map_id=route.map_id)
        result = walked.result
        io.record("result", {"outcome": result.outcome, "message": result.message, "position": result.position,
                             "attempted": result.attempted, "confirmed": result.confirmed, "resumes": walked.resumes,
                             "refusal": walked.refusal, "transient": result.transient,
                         "late_reasserts": walked.late_reasserts, "stuck": walked.stuck,
                         "float_classes": walked.float_classes}, None)
        self._record_classes(route.id, walked.float_classes)
        refusal = f"（没有再接着走：{walked.refusal}）" if walked.refusal else ""
        # after the blocking write: a stop published meanwhile, or during the message's own write, shows nothing
        announce(self.rt, f"{number} 号路线：{result.message}{refusal}（最后一段发出 {result.attempted} 步，完成 "
                          f"{result.confirmed} 步）{route_resume.report(walked)}")
        return walked

    def _record_classes(self, route_id, classes):
        """The floats' classes into the account's local record (route_resume.record_classes); a failure is logged,
        never a stop (nothing is decided on the record)."""
        if not classes or self.binding is None:
            return
        from android import route_resume
        from android.paths import DATA_ROOT
        try:
            route_resume.record_classes(DATA_ROOT, self.binding.key, route_id, classes)
        except (OSError, ValueError) as error:
            self.rt.log(f"float classes not recorded: {type(error).__name__}", detail=True)

    def read_after(self, result):
        """The card after a walk that ended on the open world (WALK_READ, or a transient stop the resume did not
        continue), then the map left onto a HUD the walker would start on. None when not read: nothing is sent after a
        walk that stopped on another screen. A screen that is not what must be there stops with that frame (open_map,
        leave)."""
        if result.outcome not in WALK_READ and not result.transient:
            return None
        card = self.open_card(STARSEA_MAP)
        if card is None:
            return None
        if card.kind != "rung":
            raise Stop("路线结束后地图卡片读不出星光结晶的数量", [self.map.card_frame])
        if self.map.leave() is None:
            return None
        return card

    def report(self, before, after, card=None):
        if before is not None and after is not None:
            gained = after - before
            line = (f"星光结晶：路线前 {before}/30，路线后 {after}/30（本趟 +{gained}）。" if gained >= 0
                    else f"星光结晶：路线前 {before}/30，路线后 {after}/30（读数变少，收集情况不确定）。")
        else:
            line = "没有读到路线前后的星光结晶数量，收集情况没有看到。"
        souls = souls_of(card)
        if souls is not None:
            line += f"星之魄 {souls}/3。"
        announce(self.rt, line)


def souls_of(card):
    """星之魄's n of n/3 on a rung card, None otherwise."""
    if card is None or card.kind != "rung":
        return None
    return dict(card.counters).get(3)


def crystal_count(card):
    """星光结晶's n of n/30 on a rung card, None otherwise."""
    if card is None or card.kind != "rung":
        return None
    return dict(card.counters).get(30)


def load_crystal_route(number):
    from navigation.models import NavigationError, load_route
    from android.paths import RESOURCE_ROOT
    from android.move import float_plan, route_goals
    route = load_route(RESOURCE_ROOT / "resource", ROUTE.format(number=number))
    if route is None or route.map_id != MAP_ID:
        raise NavigationError(f"读不出 {number} 号星光结晶路线，没有开始。")
    refusal = float_plan(route_goals(route))
    if refusal:
        raise NavigationError(refusal)
    return route


def now_utc():
    return datetime.now(timezone.utc)


def reset_window(now):
    """``(inside, start)`` for the exclusion window RESET_WINDOW_MIN either side of the 04:00 reset (UTC+8), at full
    precision with both ends inclusive (03:50:00.000 and 04:10:00.000 are inside): whether ``now`` lies in one, and
    otherwise when the next one starts (an aware datetime)."""
    from account_state import GAME_TIMEZONE
    local = now.astimezone(GAME_TIMEZONE)
    reset = local.replace(hour=RESET_MINUTE // 60, minute=RESET_MINUTE % 60, second=0, microsecond=0)
    half = timedelta(minutes=RESET_WINDOW_MIN)
    resets = [reset + timedelta(days=offset) for offset in (-1, 0, 1)]
    if any(r - half <= local <= r + half for r in resets):
        return True, None
    return False, min(r - half for r in resets if r - half > local)


def same_day(day, frames=()) -> float:
    """Stop unless it is still game day ``day`` and not within the exclusion window around the 04:00 reset
    (reset_window): a press near the reset could land on the next day, after the card and the record spoke for this
    one. Returns the seconds until the next window starts (a press's not_after is capped there)."""
    from account_state import game_day
    now = now_utc()
    inside, start = reset_window(now)
    if inside:
        raise Stop("离每日 4 点重置太近，没有按铃", list(frames))
    if game_day(now) != day:
        raise Stop("已经过了每日 4 点重置，读到的地图卡片不能代表今天，没有按铃", list(frames))
    return (start - now).total_seconds()


def run(rt, options: dict) -> bool:
    """The route; True when the walk arrived at the route's end, both counts were read and the final HUD confirmed.
    Android only (refused before anything else)."""
    dev = {"look", "tree", "scan", "walk", "route"}
    if set(options) - {"kind", "float_cap", "steer", "pos", "pass"} - dev or len(dev & set(options)) > 1:
        rt.log("星海结晶路线的参数不对，没有执行。")
        return False
    if "float_cap" in options and "walk" not in options:  # dev only, with a partial walk only (crystal_walk.FLOAT_CAP)
        rt.log("float_cap 只能和 walk 一起用（开发用），没有执行。")
        return False
    if {"steer", "pos", "pass"} & set(options) and "walk" not in options:  # dev only, with a partial walk (crystal_walk)
        rt.log("steer、pos 和 pass 只能和 walk 一起用（开发用），没有执行。")
        return False
    dev_route = None
    if "route" in options:  # dev: the bell and the markers skipped, route N walked (2 or 3)
        try:
            dev_route = int(str(options["route"]).strip())
        except ValueError:
            dev_route = None
        if dev_route not in DEV_ROUTES:
            rt.log(f"route 只能是 {'、'.join(map(str, DEV_ROUTES))}，没有执行。")
            return False
    if "scan" in options:  # the dev-only crystal-marker sessions (android.crystal_scan): scan=card, bell, choose or zoom
        from android import crystal_scan
        return crystal_scan.run(rt, options["scan"]) and not rt.stopped
    if "walk" in options:  # the dev-only partial walk of one route (android.crystal_walk): walk=N:M
        from android import crystal_walk
        return crystal_walk.run(rt, options["walk"], float_cap=options.get("float_cap"), steer=options.get("steer"),
                                **{name: options[key] for key, name in (("pos", "pos"), ("pass", "passing")) if key in options}) and not rt.stopped
    if "tree" in options:  # the dev-only 星忆晶树 (android.crystal_tree): look or collect
        from android import crystal_tree
        return crystal_tree.run(rt, options["tree"]) and not rt.stopped
    if "look" in options:  # the dev-only teleport-and-look (android.teleport_look): nothing of the route runs
        from android import teleport_look
        return teleport_look.run(rt, options["look"]) and not rt.stopped
    say(rt, NOTICE)
    say(rt, STOP_NOTE)
    say(rt, BELL_NOTE)
    from navigation.models import NavigationError
    try:
        return bool(Run(rt).run(dev_route)) and not rt.stopped
    except Stop as error:
        for index, frame in enumerate(error.frames):
            rt.diagnostic(f"android_route_stop_{index}", str(error), image=frame)
        fail(rt, str(error))
    except pages.FrameMismatch as error:  # a tap frame that was not the expected state: no retry
        rt.diagnostic("android_route_stop_0", pages.diagnostic_reason(error), image=error.frame)
        fail(rt, str(error))
    except (pages.GuardRefusal, actions.ScreenUnrecognised, NavigationError, RecordError) as error:
        frame = getattr(error, "frame", None)
        if frame is not None:
            rt.diagnostic("android_route_stop_0", pages.diagnostic_reason(error), image=frame)
        fail(rt, str(error))
    return False


def fail(rt, reason) -> bool:
    from android.device import android_user_stop
    if not rt.stopped and not android_user_stop():  # a user stop is no failure
        rt.log(f"星海结晶路线：{reason}，本次未完成。")
    return False
