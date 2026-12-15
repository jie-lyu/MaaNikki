"""Android 星忆晶树 (walking unit 2): the crystal tree by 无界枢纽, upstream's agent/daily/crystal_tree.py in quick mode
(drain mode off), on the phone client. Dev-only for now: the runner's crystal-route entry with ``--option tree=look``
(open the tree's panel, read it, close it; nothing else) or ``--option tree=collect`` (the whole task).

collect: the account told from the HUD (android.account.identify, nothing sent) -> teleport to 无界枢纽 (android.teleport;
the quest bar through the same-run linkage or the account's far-bar record, android.far_bar) -> the map opened on 星海,
its card read (the game day the bell record is keyed by), zoomed to the maximum, the tree's point (upstream: the mean of
the approach route's ring points) dragged into TARGET_ZONE -> one tap on the tree where it is drawn -> the tree's panel:
its title exactly 星忆晶树 and both counters, 存储量 n/120 and 待收获量 n/40 (or 已达上限), read the same on PANEL_READS
consecutive frames (an unreadable value never becomes zero; "寻回中" without counters: nothing to collect) -> the panel
closed by its ✕ and the map left by its back arrow onto a HUD the walker would start on -> nothing stored or ready, or
nothing ready: done, no walk, no bell (upstream's quick mode) -> this account already has a bell attempt for this game
day (crystal_route.BellRecord): no second press, so no shake either: done, reported -> xinghai_crystal_tree walked (11
points, no jumps) -> the bell pressed once (~4 s; crystal_route.Run.ring at the approach's last point: recorded before
the press, never twice a day) -> the HUD again -> xinghai_crystal_tree_loop walked once (10 points, no jumps): the
crystals shaken down are picked up by walking over them (upstream: the lap after the bell). The character stays where the
lap ends, by the tree. Upstream records an adventure entry; adventure_report is not loaded by an Android run
(android.isolation), so nothing is recorded there.

look: the same up to the panel closed and the map left (teleport included: walking and the HUD checks on 星海 need the
run's own confirmed teleport, move.first_frame_rule), the panel's frames saved UID-masked, no bell, no walk.

Unseen on the device when written (fit from the first session's frames): the tree's marker on the phone map at the
maximum zoom, the panel's layout and wording, whether the panel has the point panel's ✕. Any screen that is not the
expected one stops with its frame saved; nothing in the panel is ever tapped but its ✕.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import math
import re
import time

TREE = "星忆晶树"
COUNTERS = (("stored", "存储量", 120), ("ready", "待收获量", 40))  # upstream's captions and capacities
RECOVERING = "星忆晶树寻回中"
APPROACH = "xinghai_crystal_tree"
LOOP = "xinghai_crystal_tree_loop"
TREE_ZONE = (100, 440, 1100, 280)  # where the panel's text is read (x, y, w, h): the point panel's zone and above it
LINE_GAP = 12  # OCR boxes whose centres lie this close vertically form one line (read left to right)
TAP_BOX = 24  # px: the box tapped around the tree's screen position
PANEL_READS = 2  # consecutive agreeing readings
PANEL_WAIT = 6
CLOSE_WAIT = 4
AFTER_BELL_WAIT = 15.0
AFTER_BELL_PAUSE = 1.0  # upstream: the shaken crystals reach the ground before the lap


# ---- the panel: pure logic (upstream's read_panel / is_recovering_without_counters on OCR lines) ----

def panel_lines(rows, zone=TREE_ZONE) -> list[str]:
    """``rows`` ((text, box) OCR rows) inside ``zone`` joined into lines: boxes whose vertical centres lie within
    LINE_GAP of a line's first box, left to right, whitespace dropped, the full-width slash made plain."""
    x0, y0, w, h = zone
    inside = []
    for text, box in rows:
        if len(box) != 4:
            continue
        cx, cy = box[0] + box[2] / 2, box[1] + box[3] / 2
        if x0 <= cx <= x0 + w and y0 <= cy <= y0 + h:
            inside.append((cy, box[0], re.sub(r"\s+", "", str(text)).replace("／", "/")))
    lines = []
    for cy, x, text in sorted(inside):
        if lines and abs(cy - lines[-1][0]) <= LINE_GAP:
            lines[-1][1].append((x, text))
        else:
            lines.append((cy, [(x, text)]))
    return [ "".join(text for _x, text in sorted(parts)) for _cy, parts in lines if any(t for _x, t in parts)]


def counter(lines, caption, capacity):
    """The count after ``caption`` (n/capacity, 0 <= n <= capacity; 已达上限: capacity) when the caption appears
    exactly once in ``lines``; None for anything else (a missing, doubled or unreadable value never becomes zero)."""
    pattern = re.compile(re.escape(caption) + r"(?:[:：]?(\d+)/(\d+)|[:：]?已达上限)")
    found = [match for line in lines for match in pattern.finditer(line)]
    if len(found) != 1 or sum(line.count(caption) for line in lines) != 1:
        return None
    match = found[0]
    if match.group(1) is None:
        return capacity
    count, total = int(match.group(1)), int(match.group(2))
    return count if total == capacity and 0 <= count <= total else None


def tree_panel(lines):
    """``("counts", {"stored": n, "ready": m})`` for the tree's panel with both counters; ``("recovering", None)``
    for its panel saying 寻回中 with neither caption nor any n/m; ``("unknown", None)`` otherwise (no line exactly
    星忆晶树 included)."""
    if TREE not in lines:
        return "unknown", None
    values = {key: counter(lines, caption, capacity) for key, caption, capacity in COUNTERS}
    if all(value is not None for value in values.values()):
        return "counts", values
    joined = "".join(lines)
    if RECOVERING in joined and not any(caption in joined for _k, caption, _c in COUNTERS) \
            and not re.search(r"\d+/\d+", joined):
        return "recovering", None
    return "unknown", None


def plan(counts):
    """Upstream's quick mode on the counts: ``("empty", message)``, ``("not_ready", message)`` or
    ``("collect", message)``."""
    stored, ready = counts["stored"], counts["ready"]
    if stored + ready == 0:
        return "empty", "星忆晶树没有存储或待收获的结晶，本次跳过。"
    if ready == 0:
        return "not_ready", (f"星忆晶树当前树上暂无待收获结晶（存储 {stored}/120 正在缓慢凝结），本次先跳过。")
    return "collect", "正在前往星忆晶树，摇铃一次并绕树收取当前批次结晶。"


def tree_point(route):
    """Upstream's tree position: the mean of the approach route's points after the first (the ring around it)."""
    ring = route.points[1:]
    return sum(p.x for p in ring) / len(ring), sum(p.y for p in ring) / len(ring)


# ---- the run ----

def _crystal_route():
    from android import crystal_route
    return crystal_route


class TreeRun:
    """The tree on one Runtime; built on crystal_route.Run (account, bell record, the bell press, the map flow)."""

    def __init__(self, rt, **parts):
        self.rt = rt
        self.base = _crystal_route().Run(rt, **parts)
        self.map = self.base.map
        self.saved = None  # the folder of the panel's frames (look)

    def routes(self):
        from android.move import float_jumps, route_goals
        from android.paths import RESOURCE_ROOT
        from navigation.models import NavigationError, load_route
        approach = load_route(RESOURCE_ROOT / "resource", APPROACH)
        loop = load_route(RESOURCE_ROOT / "resource", LOOP)
        if approach is None or loop is None or approach.map_id != "starsea" or loop.map_id != "starsea":
            raise NavigationError("星忆晶树收集路线无法读取。")
        if any(goal.jump for route in (approach, loop) for goal in route_goals(route)) \
                or float_jumps(route_goals(approach) + route_goals(loop)):
            raise NavigationError("星忆晶树的路线里有跳跃点，安卓上这一版不跳，没有开始。")
        return approach, loop

    # -- the panel --

    def _tap_tree(self, pose, point):
        from android import pages
        from android.teleport import MAP_TITLE, TARGET_ZONE, Stop, blank_at, guard, in_zone

        def tree(look):
            if look.state != "map" or not pages.is_exactly(look.screen, MAP_TITLE) \
                    or not self.map._same_view(look.frame, pose):
                return None
            x, y = pose.to_screen(*point)
            if not in_zone((x, y), TARGET_ZONE):
                return None
            residual = self.map.world.residual(look.frame, self.map.view_of(look.frame, pose))
            if blank_at(residual, (x, y)):  # nothing drawn where the tree's marker should be
                return None
            box = [round(x) - TAP_BOX // 2, round(y) - TAP_BOX // 2, TAP_BOX, TAP_BOX]
            guard(look.recognize, box, look.frame)
            return {"target": box}
        if not self.map.send(f"点{TREE}", tree):
            return None
        found = self.map.wait(f"打开{TREE}的详情", lambda state, f, r: state == "panel", ("map", "transition"),
                              PANEL_WAIT)
        if found is None:
            return None
        if found[0] != "panel":
            raise Stop(f"点{TREE}之后出现了不该出现的画面", [found[2]])
        return found

    def read_panel(self):
        """PANEL_READS consecutive agreeing readings of the tree's panel: ``(kind, counts, frames)``; Stop on anything
        else (with the frame), None when the run stopped."""
        from android import pages
        from android.move import SCREEN_TEXT
        from android.teleport import MAP_TITLE, Stop, _rows
        last, frames = None, []
        start = time.monotonic()
        while not self.rt.stopped:
            found = self.map.wait(f"读取{TREE}的详情", lambda state, f, r: state == "panel", (), 0)
            if found is None:
                return None
            state, screen, frame, recognize = found
            frames.append(frame)
            if not pages.is_exactly(screen, MAP_TITLE):
                raise Stop(f"读取{TREE}的详情时画面不是地图", [frame])
            reading = tree_panel(panel_lines(_rows(recognize(SCREEN_TEXT))))
            if reading[0] != "unknown" and reading == last:
                return reading[0], reading[1], frames[-PANEL_READS:]
            last = reading
            if time.monotonic() - start >= PANEL_WAIT:
                raise Stop(f"读不出{TREE}的存储量和待收获量", [frame])
            self.rt.pause(0.25)
        return None

    def close_panel(self):
        """The panel's ✕ (the point panel's close template, on the tree's own panel on both tap frames), then the
        map left by its back arrow onto a HUD the walker would start on (Teleport.leave)."""
        from android import actions, pages
        from android.move import SCREEN_TEXT
        from android.teleport import MAP_TITLE, PANEL_CLOSE, _rows, guard

        def close(look):
            if look.state != "panel" or not pages.is_exactly(look.screen, MAP_TITLE):
                return None
            if tree_panel(panel_lines(_rows(look.recognize(SCREEN_TEXT))))[0] == "unknown":
                return None
            result = look.recognize(PANEL_CLOSE)
            if not actions._hit(result):
                return None
            guard(look.recognize, actions._box(result), look.frame)
            return {"target": actions._box(result)}
        if not self.map.send(f"关闭{TREE}的详情", close):
            return None
        if self.map.wait(f"关闭{TREE}的详情", lambda state, f, r: state == "map", ("panel", "transition"),
                         CLOSE_WAIT) is None:
            return None
        return self.map.leave()

    def at_hub(self, hub):
        """Case (B) (orchestrator 2026-12-06 00:40): the character already at 无界枢纽: a fresh open-world frame (the
        walker's classes) with a reliable minimap fix hinted with the hub's point within move.LINK_RADIUS_U of it, on
        the 星海 reader. Nothing is sent. ``(fix, frame)``, else None. A frame the walker would stop on ("other": a
        stop screen such as 「重复登录提醒」, a dialog, a page) stops here with that frame (unit 1+2 review, finding 1:
        it must not fall through to the teleport branch and be forgotten if it clears). A frame the walker waits
        through (since 2026-12-07 a transition, the HUD not fully exposed: up to move.HUD_WAIT_S; a blank capture) is
        waited through, then stops with it (12-06 18:01: such a frame fell through to the teleport, which cannot tap
        the pillar under the character's own marker)."""
        from android.move import HUD_WAIT_S, LINK_RADIUS_U, MOVE_KINDS, POLL_S, TRACK_SEARCH, _distance
        from android.teleport import STARSEA_MAP, Stop
        from navigation.models import NavigationError
        reader = self.map.reader
        if getattr(reader, "map_id", None) != STARSEA_MAP:
            return None
        since = time.monotonic()
        while True:
            obs = self.map.io.observe()
            if obs is None:
                return None
            if obs.kind == "other":
                raise Stop(f"晶树任务开始时的画面不是可以开始的大世界：{obs.reason or '认不出的画面'}；什么都没有发",
                           [obs.frame])
            if obs.kind in MOVE_KINDS:
                break
            if time.monotonic() - since >= HUD_WAIT_S:
                raise Stop(f"晶树任务开始时大世界的界面 {HUD_WAIT_S:.0f} 秒没有完整露出；什么都没有发", [obs.frame])
            if not self.rt.pause(POLL_S):
                return None
        point = (float(hub["x"]), float(hub["y"]))
        try:
            fix = reader.fix(obs.frame, point, TRACK_SEARCH)
        except NavigationError:
            return None
        return (fix, obs.frame) if fix.reliable and _distance((fix.x, fix.y), point) <= LINK_RADIUS_U else None

    def open_in_place(self, hub):
        """Case (B): the map opened from the hub with the map not known (Teleport.open_map: move.map_input_rule), its
        first frame's region card positively 星海, else stop with that frame (nothing more is tapped); the linkage
        built from the account's far-bar record when there is one of another map (move.link_in_place; not needed for
        a name-only bar on 星海 since (ii)), then the 星海 card read. None when the run stopped."""
        from android import far_bar
        from android.move import link_in_place
        from android.teleport import STARSEA, STARSEA_MAP, Stop, region_card
        entry = self.map.open_map(None)
        if entry is None:
            return None
        region = region_card(entry.recognize) if entry.state == "map" else None
        if far_bar.region_map(region) != STARSEA_MAP:
            raise Stop(f"在{crystal_route_hub()}开始，但打开的地图卡片不是星海，没有继续", [entry.frame])
        # the linkage only where the account has a far-bar record of another map: since (ii) (the maintainer
        # 2026-12-07) a name-only bar on 星海 starts the walk without it (Codex p7-nameonly-l34-r1 finding 1)
        link_in_place(self.rt, STARSEA_MAP, (hub["x"], hub["y"]), far_bar.region_map(region))
        if not self.map.region(STARSEA, entry):
            return None
        return self.base.card()

    def observe(self, approach, look=False, in_place=None):
        """The tree's panel opened from the open world on 星海 (after the run's teleport; ``in_place``: the hub's
        checkpoint when the run starts there, case (B), open_in_place), read and closed: ``(kind, counts)``; None
        when the run stopped."""
        from android.teleport import STARSEA_MAP, Stop
        card = self.open_in_place(in_place) if in_place is not None else self.base.open_card(STARSEA_MAP)
        if card is None:
            return None
        self.day = self.map.card_day
        if not self.map.zoom():
            return None
        point = tree_point(approach)
        pose = self.map.center(TREE, *point)
        if pose is None or self._tap_tree(pose, point) is None:
            return None
        reading = self.read_panel()
        if reading is None:
            return None
        kind, counts, frames = reading
        if look:
            self.keep(frames)
        if self.close_panel() is None:
            if self.rt.stopped:
                return None
            raise Stop(f"{TREE}的详情没有关好，没有继续", [frames[-1]])
        return kind, counts

    def keep_look(self, name, look=None):
        """One frame kept, UID-masked, in the run's tree folder (tree=walk: before and after the bell); a fresh
        capture when ``look`` is not given (nothing sent)."""
        from android.paths import android_output_dir
        from android.session import masked_frame
        from diagnostics import save_image
        look = look or self.map.capture()
        if look is None:
            return
        self.saved = self.saved or android_output_dir("android_tree", datetime.now().strftime("%Y%m%d-%H%M%S"))
        self.saved.mkdir(parents=True, exist_ok=True)
        save_image(self.saved / f"{name}.png", masked_frame(look.frame))

    def keep(self, frames):
        from android.paths import android_output_dir
        from android.session import masked_frame
        from diagnostics import save_image
        self.saved = android_output_dir("android_tree", datetime.now().strftime("%Y%m%d-%H%M%S"))
        self.saved.mkdir(parents=True, exist_ok=True)
        for index, frame in enumerate(frames):
            save_image(self.saved / f"{index:02d}-panel.png", masked_frame(frame))

    # -- walking and the bell --

    def bell(self, at, keep) -> bool:
        """One bell press at ``at`` (crystal_route.Run.ring: the per-account record first, at most once a game day),
        then a HUD the walker would start on (anything else stops with its frame), then AFTER_BELL_PAUSE. ``keep``:
        a UID-masked frame before and after (tree=walk)."""
        if keep:
            self.keep_look("bell-before")
        if not self.base.ring(at, self.day):
            return False
        after = self.map.await_hud("按铃之后", AFTER_BELL_WAIT)
        if after is None:
            return False
        if keep:
            self.keep_look("bell-after", after)
        return self.rt.pause(AFTER_BELL_PAUSE)

    def verify(self, approach, loop, hub, start, goals) -> bool:
        """tree=walk (orchestrator 2026-12-06 18:4x, D): the bell first, at the hub on a quiet open-world frame, when
        this account has no bell attempt today (the game's own reminder asks for it); then the approach route and the
        lap, never a second bell (with an attempt already recorded: no bell, the walk and the lap as before)."""
        from android.teleport import announce, stopping
        from android import crystal_route as cr
        if self.base.record.attempt(self.day) is None:
            if not self.bell({"name": cr.HUB, "x": hub["x"], "y": hub["y"]}, keep=True):
                return False
        else:
            announce(self.rt, "开发验证：这个账号今天已经按过一次铃，不再按；照样走前往路线和绕树。")
        walked = self.walk(approach, start, "前往星忆晶树", goals)
        if not walked.ok:
            return False
        if not lap_allowed(datetime.now(timezone.utc)):
            announce(self.rt, f"开发验证：不在批准绕树的时间里（{lap_window_text()}），不再绕树，停在前往路线终点。")
            return not stopping(self.rt)
        end = approach.points[-1]
        lap = self.walk(loop, (end.x, end.y), "绕树收集")
        return lap.ok and not stopping(self.rt)

    def walk(self, route, hint, label, goals=None):
        """``goals``: the route's own goals unless given (case (B): approach_goals)."""
        from android.move import Walker, route_goals
        from android.paths import android_output_dir
        from android.teleport import announce
        from android.walk_diagnostics import DiagnosticIo
        folder = android_output_dir("android_tree", datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + route.id)
        io = DiagnosticIo(self.rt, folder)
        io.record("start", {"route": route.id, "hint": list(hint), "start_radius": route.start_radius,
                            "timeout": route.timeout}, None)
        walker = Walker(io, self.base.reader, allow_jump=False, map_id=route.map_id)
        result = walker.walk(goals or route_goals(route), hint, route.timeout, start_radius=route.start_radius)
        io.record("result", {"outcome": result.outcome, "message": result.message, "position": result.position,
                             "attempted": result.attempted, "confirmed": result.confirmed}, None)
        announce(self.rt, f"{label}：{result.message}（发出 {result.attempted} 步，完成 {result.confirmed} 步）")
        return result

    def run(self, mode) -> bool:
        from android.teleport import Stop, announce, say, stopping
        cr = _crystal_route()
        approach, loop = self.routes()
        hub = cr.checkpoint(cr.HUB)
        if not self.base.identify_account():
            return False
        found = self.at_hub(hub)  # case (B): no teleport onto the point stood on
        in_place = hub if found is not None else None
        start, goals = (hub["x"], hub["y"]), None
        if found is not None:
            fix, frame = found
            start = (fix.x, fix.y)
            goals = approach_goals(approach, start)  # checked before any tap: a walk the walker would refuse
            if goals is None:
                raise Stop(OFF_ROUTE, [frame])
        if in_place is None and self.map.transport(hub) is None:
            return False
        observed = self.observe(approach, look=mode == "look", in_place=in_place)
        if observed is None:
            return False
        kind, counts = observed
        if kind == "recovering":
            announce(self.rt, "星忆晶树当前处于「寻回中」且未显示可收取计数，本次跳过。")
            return not stopping(self.rt)
        announce(self.rt, f"星忆晶树：存储 {counts['stored']}/120，待收获 {counts['ready']}/40。")
        if mode == "look":
            say(self.rt, f"只看晶树：详情已读、已关闭，存了 {PANEL_READS} 张图（UID 已遮），没有按铃、没有走路。")
            return not stopping(self.rt)
        step, message = plan(counts)
        if mode == "walk":  # dev verification (orchestrator 2026-12-06 00:55): the walk and the bell whatever the counts
            step, message = "collect", walk_message()
        announce(self.rt, message)
        if step != "collect":
            return not stopping(self.rt)
        cr.same_day(self.day)
        if mode == "walk":
            return self.verify(approach, loop, hub, start, goals)
        if self.base.record.attempt(self.day) is not None:
            announce(self.rt, "这个账号今天已经按过一次铃（本工具每个账号每天最多按一次），没有再按，也就没有去绕树；"
                              "树上的结晶留到明天，或者手动摇铃后绕树捡。")
            return not stopping(self.rt)
        walked = self.walk(approach, start, "前往星忆晶树", goals)
        if not walked.ok:
            return False
        end = approach.points[-1]
        if not self.bell({"name": TREE, "x": end.x, "y": end.y}, keep=False):
            return False
        say(self.rt, "正在绕树收集落地结晶。")
        lap = self.walk(loop, (end.x, end.y), "绕树收集")
        if stopping(self.rt):
            return False
        if lap.ok:
            announce(self.rt, f"星忆晶树：已摇铃并绕树一圈；开始时待收获 {counts['ready']}/40（之后没有再读面板确认）。"
                     + (f"另有存储 {counts['stored']}/120 会缓慢凝结。" if counts["stored"] else ""))
        return lap.ok


def _beijing(moment) -> str:
    return moment.astimezone(timezone(timedelta(hours=8))).strftime("%m-%d %H:%M")


def lap_window_text() -> str:
    """The lap window in the words of tree=walk's messages, from WALK_LAP_FROM / WALK_LAP_UNTIL in UTC+8 (Codex
    p7-nameonly-l34-r1 finding 3: the words had stayed at the first window's end)."""
    return f"{_beijing(WALK_LAP_FROM)} 到 {_beijing(WALK_LAP_UNTIL)} 北京时间"


def walk_message() -> str:
    return ("开发验证（tree=walk）：不论读数，先在无界枢纽按铃一次（这个账号今天没按过时），再走前往路线，"
            f"在 {_beijing(WALK_LAP_UNTIL)}（北京时间）之前再绕树一圈；不再按第二次铃。")
# The lap of tree=walk only inside one absolute window: the verification session the orchestrator approved for the
# 2026-12-06 game day (its 17:20 JST message: the approach route, the bell at its end, the lap), from 17:00 JST that
# day to the game day's end, the 04:00 UTC+8 reset (account_state.game_day). The 12-05/06 night's window (until
# 02:00 JST, 00:55 approval) has passed; absolute times both ends (unit 1+2 review, finding 3: an hour-of-day window
# reopened at noon). Extended by the orchestrator on 2026-12-07 03:24 JST to the 12-07 game day's end (12-08 04:00
# UTC+8) for the new screen rule's first device sessions (still a dev option, tree=walk only).
WALK_LAP_FROM = datetime(2026, 12, 6, 17, 0, tzinfo=timezone(timedelta(hours=9)))
WALK_LAP_UNTIL = datetime(2026, 12, 8, 4, 0, tzinfo=timezone(timedelta(hours=8)))


def lap_allowed(now) -> bool:
    """``now`` an aware datetime; a naive one is refused (no lap)."""
    return now.tzinfo is not None and WALK_LAP_FROM <= now < WALK_LAP_UNTIL


OFF_ROUTE = ("角色在无界枢纽附近（10 单位以内），但不在前往晶树的路线附近：从这里传送不了（地图上角色的标记会盖住枢纽的传送点），"
             "也走不上路线。请把角色移到枢纽的传送点上或路线上，或者离开枢纽 10 单位以外，再开始。什么都没有发。")


def approach_goals(route, here):
    """Case (B)'s walk of the approach route from ``here`` (the hub fix; unit 1+2 review, finding 2: a stop on the
    approach 6-10 units from the hub left every restart refused by the walker after the map taps). The route's own
    goals when ``here`` lies within its start radius of the first point (as the walker checks); otherwise, when
    ``here`` lies within the start radius of a segment of the route, a first goal at the nearest point of that
    segment (the same straight walk of at most the start radius the route's own start allows) followed by the
    route from the segment's end; else None (nothing is tapped or walked)."""
    from android.move import Goal, route_goals
    goals = route_goals(route)
    radius = route.start_radius
    if math.dist(here, (goals[0].x, goals[0].y)) <= radius:
        return goals
    best = None
    for index in range(len(goals) - 1):
        (ax, ay), (bx, by) = (goals[index].x, goals[index].y), (goals[index + 1].x, goals[index + 1].y)
        length = (bx - ax) ** 2 + (by - ay) ** 2
        t = 0.0 if not length else max(0.0, min(1.0, ((here[0] - ax) * (bx - ax) + (here[1] - ay) * (by - ay)) / length))
        point = (ax + t * (bx - ax), ay + t * (by - ay))
        gap = math.dist(here, point)
        if gap <= radius and (best is None or gap < best[0]):
            best = (gap, index, point)
    if best is None:
        return None
    _gap, index, point = best
    return [Goal(point[0], point[1], goals[index + 1].radius)] + goals[index + 1:]


def crystal_route_hub():
    return _crystal_route().HUB


def run(rt, mode) -> bool:
    """The tree (``mode`` "collect" or "look"); errors end as in crystal_route.run."""
    if mode not in ("collect", "look", "walk"):
        rt.log("星忆晶树：参数 tree 只能是 collect、look 或 walk（开发验证），没有执行。")
        return False
    cr = _crystal_route()
    from android import actions, pages
    from android.teleport import Stop
    from navigation.models import NavigationError
    try:
        return bool(TreeRun(rt).run(mode)) and not rt.stopped
    except Stop as error:
        for index, frame in enumerate(error.frames):
            rt.diagnostic(f"android_tree_stop_{index}", str(error), image=frame)
        cr.fail(rt, str(error))
    except pages.FrameMismatch as error:
        rt.diagnostic("android_tree_stop_0", pages.diagnostic_reason(error), image=error.frame)
        cr.fail(rt, str(error))
    except (pages.GuardRefusal, actions.ScreenUnrecognised, NavigationError, cr.RecordError) as error:
        frame = getattr(error, "frame", None)
        if frame is not None:
            rt.diagnostic("android_tree_stop_0", pages.diagnostic_reason(error), image=frame)
        cr.fail(rt, str(error))
    return False
