"""Dev-only partial walk of one 星海 crystal route (walking lead 44; the orchestrator's decision 4 of 2026-12-08, the
first real float): MaaNikki_AndroidCrystalRoute --option walk=N:M walks route N's points 0..M (upstream's route data,
android.move.route_goals, cut after point M) with the walker's own rules, then only captures frames. No bell, no map,
no markers, no teleport, nothing recorded per account. walk=N:K-M (lead 46, verifying a route a stretch at a time
from where the last stretch ended): points K..M, the first trusted fix within MID_START_RADIUS of point K; point K
must be a plain point (no jump, no float: the walk does not know the way into it).

The start: wherever the character stands; the walker's first trusted fix must lie within the route's start radius of
point 0 (otherwise nothing is sent), so the caller puts the character there first (route 2: 无界枢纽). The cut route
must pass android.move.float_plan (every float point fits the model from the point before it) before anything is
sent; jumps (single hops) and floats are allowed, as the full route would ask. A stop of the walk (a prompt, a
dialogue, a structure, an implausible landing) is the walker's own and leaves the character where it stopped.
After the walk, unless it was stopped by the user, CAPTURES frames are saved (UID-masked) AFTER_GAP_S apart, and the
result says where the walk ended. Since lead 54 (orchestrator 2026-12-10, decision 2) the walk resumes by itself after
transient stops, at most android.route_resume.RESUMES_MAX times (stale ones STALE_RESUMES_MAX, risk 542), exactly as
the product's walk does; each resume is logged and reported.
"""
from __future__ import annotations

from datetime import datetime
import re
import time

from android.teleport import announce, say, stopping

ROUTES = range(1, 9)  # xinghai_crystal_1 .. _8
CAPTURES = 4
AFTER_GAP_S = 0.5
MID_START_RADIUS = 3.0  # walk=N:K-M with K > 0: the character must already stand at point K
_SPEC = re.compile(r"^\s*(\d{1,2})\s*:\s*(?:(\d{1,3})\s*-\s*)?(\d{1,3})\s*$")


def parse(value) -> tuple[int, int, int]:
    """``(route, first, last)`` from "N:M" (first 0) or "N:K-M"; ValueError (Chinese) unless N is a crystal route,
    M at least 1 and K under M."""
    match = _SPEC.match(str(value or ""))
    if not match:
        raise ValueError("walk 的格式是 路线号:最后一个点 或 路线号:第一个点-最后一个点（例如 2:12、2:12-16）")
    route, first, last = int(match.group(1)), int(match.group(2) or 0), int(match.group(3))
    if route not in ROUTES:
        raise ValueError(f"walk 的路线号 {route} 不是 1–8")
    if last < 1:
        raise ValueError("walk 的最后一个点至少是 1")
    if first >= last:
        raise ValueError("walk 的第一个点要小于最后一个点")
    return route, first, last


def goals_for(route, last, first=0, limits=None):
    """The route's goals ``first``..``last``; ValueError when the route has no point ``last`` or point ``first`` is
    a jump or float point; the float plan's refusal (NavigationError, under the walk's ``limits``) when a float point
    of the cut does not fit."""
    from dataclasses import replace
    from navigation.models import NavigationError
    from android.move import float_plan, route_goals
    goals = route_goals(route)
    if last >= len(goals):
        raise ValueError(f"walk 的最后一个点 {last} 超出路线（共 {len(goals)} 个点，从 0 数）")
    if goals[first].jump:
        raise ValueError(f"walk 的第一个点 {first} 是跳跃或漂浮的点，不能从那里开始")
    goals = [replace(goal, number=index) for index, goal in enumerate(goals[first:last + 1], first)]  # route numbers
    refusal = float_plan(goals, limits)
    if refusal:
        raise NavigationError(refusal)
    return goals


# float_cap=S (dev only, with walk= only; the orchestrator 12-10 10:5x, walking lead 58): the longest float hold for this
# partial walk, strictly below move.FLOAT_MAX_HOLD_S and at least FLOAT_CAP_MIN_S, so that the step-forward rule (risk
# 511, Walker._float_aim's "advance") can be flown on a float whose miss lands on ground (route 3's 32 -> 33 at 2.85 s)
# before route 5's 17 -> 18 needs it. It only ever lowers the bound: a WalkLimits given to this walk's route check and
# walkers (resumed ones too), never written into move.FLOAT_MAX_HOLD_S, so no other walk sees it (refactor stage 7).
FLOAT_CAP_MIN_S = 2.0


def parse_cap(value):
    """The float_cap value in seconds, or ValueError (in Chinese) unless FLOAT_CAP_MIN_S <= S < move.FLOAT_MAX_HOLD_S."""
    from android import move
    try:
        cap = round(float(str(value).strip()), 3)
    except ValueError:
        raise ValueError(f"float_cap 要写秒数（{FLOAT_CAP_MIN_S}–{move.FLOAT_MAX_HOLD_S} 秒以下）") from None
    if not FLOAT_CAP_MIN_S <= cap < move.FLOAT_MAX_HOLD_S:
        raise ValueError(f"float_cap 只能比产品的 {move.FLOAT_MAX_HOLD_S} 秒短、不短于 {FLOAT_CAP_MIN_S} 秒（写的是 {value}）")
    return cap


def run(rt, value, float_cap=None, steer=None, pos=None, passing=None) -> bool:
    """The partial walk; True when the walker arrived at point M (the captures after it are evidence only).
    ``float_cap``: the dev option's value (parse_cap), the longest float hold for this walk only. ``steer``: "chain"
    (dev only, with --fast-frames; risk 807): the walker's plain ground legs as steered pushes (move.Walker._steerable).
    ``pos``: "tracked" (dev only, with steer=chain; risk 1004): the walker on a walk_position.TrackedPosition, the
    pushes reading every tick through it (android.steer_tracked), the route's named stretches (walk_routes.STRETCHES)
    each crossed by one push from its stop point (walk_position.Crossing; its passed points and end left out).
    ``passing``: the dev option pass=on (only with steer=chain pos=tracked; risk 1015): a push passes plain route points
    on without a lift (steer_tracked.Passes)."""
    from android import move
    if steer is not None and steer != "chain":
        rt.log("结晶路线分段走（开发用）：steer 只能是 chain，没有执行。")
        return False
    if pos is not None and (pos != "tracked" or steer != "chain"):
        rt.log("结晶路线分段走（开发用）：pos 只能是 tracked，而且要和 steer=chain 一起用，没有执行。")
        return False
    if passing is not None and (passing != "on" or pos != "tracked"):
        rt.log("结晶路线分段走（开发用）：pass 只能是 on，而且要和 steer=chain pos=tracked 一起用，没有执行。")
        return False
    extra = {"passing": True} if passing == "on" else {}  # the default calls as before
    if float_cap is None:
        return _run(rt, value, steer=steer, pos=pos, **extra)
    try:
        cap = parse_cap(float_cap)
    except ValueError as error:
        rt.log(f"结晶路线分段走（开发用）：{error}，没有执行。")
        return False
    from android.walk_limits import WalkLimits
    say(rt, f"结晶路线分段走（开发用）：这一次漂浮最长按住 {cap} 秒（开发用的上限，比产品的 {move.FLOAT_MAX_HOLD_S} 秒短）。")
    return _run(rt, value, cap, steer=steer, limits=WalkLimits(float_max_hold_s=cap), pos=pos, **extra)


def tracked(io, reader, route, goals, first, last, limits=None, clock=time.monotonic, passing=False):
    """pos=tracked's pieces for goals ``first``..``last`` of ``route``: (the goals, each with its route number
    (Goal.number; a stop point after the point before it, Goal.after), with each named stretch's stop point in
    place of its passed points and without its end point, each route stop point before its point (risk 1010), a
    walker factory for route_resume.walk building Walkers on a TrackedPosition that knows the crossings, the steered chain's judge reading through the latest walker's position).
    ``passing`` (pass=on, risk 1015): the judges pass the goals of steer_tracked.Passes on."""
    from dataclasses import replace
    from android.move import STEER_MIN_U, Walker
    from android.steer_tracked import Passes, judge_for
    from android.walk_diagnostics import TrackLog
    from android.walk_position import TrackedPosition
    from android.walk_routes import Goal, stops_for, stretches_for, zones_for
    from android.walk_zone import Zone
    stretches = stretches_for(route.id, first, last)
    before = {index: stop for stop, index in stops_for(route.id, first, last)}  # a stop point splits its leg in two
    legs_at = {index: [(goals[index - first].x, goals[index - first].y), *([before[index]] if index in before else [])]
               for index in range(first, last + 1)}  # a leg: its goal's position (TrackedPosition.hold_for, risk 1011)
    zones = [Zone(points, [p for leg in legs for p in legs_at[leg]]) for points, legs in zones_for(route.id, first, last)]
    crossings = [(stop, start, (goals[end - first].x, goals[end - first].y), (goals[end + 1 - first].x,
                                                                         goals[end + 1 - first].y))
                 for stop, start, end, _ in stretches]
    stops = {min(passed, default=end): stop for stop, _, end, passed in stretches}
    left_out = {index for _, _, end, passed in stretches for index in (*passed, end)}
    kept = []
    for index, goal in enumerate(goals, first):
        if index in before:  # a route stop point (risk 1010): a plain waypoint with its point's radius, after index - 1
            kept.append(Goal(float(before[index][0]), float(before[index][1]), radius=goal.radius, number=index - 1,
                             after=True))
        if index in stops:  # the stop point: a plain waypoint with the first passed point's radius, after index - 1
            kept.append(replace(goal, x=float(stops[index][0]), y=float(stops[index][1]), number=index - 1, after=True))
        if index not in left_out:
            kept.append(replace(goal, number=index))
    passes = Passes(kept, route.id, STEER_MIN_U) if passing else None  # the walk's whole table (a resume: a tail of it)
    current, positions, log = [], [], TrackLog(io, zones)  # what each position saw: walk.jsonl "track" lines

    def made_position():
        if positions:  # the walker before (a resume): its last records written first
            positions[-1].flush()
        positions[:] = [TrackedPosition(crossings, zones, sink=log)]
        return positions[0]

    def make():
        walker = Walker(io, reader, clock=clock, allow_jump=True, allow_float=True, map_id=route.map_id,
                        limits=limits, position=made_position)
        current[:] = [judge_for(walker.pos, passes)]
        return walker
    make.flush = lambda: positions[-1].flush() if positions else None  # the walk's end (crystal_walk._run)

    def latest(*args):  # the latest walker's judge factory, its ``bound`` too (steer_tracked._Judges)
        return current[0](*args)
    latest.bound = lambda *args: current[0].bound(*args)
    return kept, make, latest


def _run(rt, value, cap=None, steer=None, limits=None, pos=None, passing=False) -> bool:
    from navigation.models import NavigationError, load_route
    from android.paths import RESOURCE_ROOT, android_output_dir
    try:
        number, first_index, last = parse(value)
        route = load_route(RESOURCE_ROOT / "resource", f"xinghai_crystal_{number}")
        if route is None or route.map_id != "starsea":
            raise NavigationError(f"读不出 {number} 号星光结晶路线，没有开始。")
        goals = goals_for(route, last, first_index, limits)
    except (ValueError, NavigationError) as error:
        rt.log(f"结晶路线分段走（开发用）：{error}，没有执行。")
        return False
    say(rt, f"结晶路线分段走（开发用）：{number} 号路线第 {first_index}–{last} 个点，走完只截图；不按铃、不开地图、不传送。")
    # the account told from the HUD first (nothing sent; android.teleport_look.identify_account, as look= does), so the
    # walker's per-account records (the 星海 reference of risk 557, android.far_bar) are this account's
    from android.teleport import Stop
    from android.teleport_look import identify_account
    try:
        if not identify_account(rt):
            return False
    except Stop as error:
        rt.log(f"结晶路线分段走（开发用）：{error}。")
        return False
    from android import route_resume
    from android.minimap import MinimapReader
    from android.move import route_goals
    from android.walk_diagnostics import DiagnosticIo
    folder = android_output_dir("android_route", datetime.now().strftime("%Y%m%d-%H%M%S"))
    io = DiagnosticIo(rt, folder)
    first = goals[0]
    start_radius = route.start_radius if first_index == 0 else MID_START_RADIUS
    io.record("start", {"route": route.id, "first": first_index, "last": last, "points": len(goals),
                        "start_radius": start_radius, "timeout": route.timeout}, None)
    reader = MinimapReader(route.map_id)
    steer_log = factory = judge = None
    if pos == "tracked":
        goals, factory, judge = tracked(io, reader, route, goals, first_index, last, limits, **({"passing": True} if passing else {}))
        try:  # the tracked goals with their route numbers (the analysis page); a diagnostic line never stops the walk
            io.record("goals", {"goals": [[g.number, g.after, round(g.x, 2), round(g.y, 2)] for g in goals]}, None)
        except Exception:  # noqa: BLE001
            pass
    if steer == "chain":
        from android.walk_probe import chain_steer
        steer_log = chain_steer(rt, io, reader, judge)
        if steer_log is None:
            rt.log("结晶路线分段走（开发用）：steer=chain 需要快速截图（--fast-frames）在运行，没有执行。")
            return False
        say(rt, "结晶路线分段走（开发用）：地面的普通腿用转向推动（开发用，risk 807）；跳、漂浮、等待、起飞点照旧。"
            + ("过点不停（pass=on）：经过普通路线点不抬手，在动作点、大转弯和界限处才停下看。" if passing else ""))
        io.record("steer", {"mode": steer, **({"pos": pos} if pos else {}), **({"pass": "on"} if passing else {})}, None)
    try:
        walked = route_resume.walk(io, reader, goals, (first.x, first.y), route.timeout,
                                   start_radius=start_radius, map_id=route.map_id, numbered_from=first_index,
                                   before=route_goals(route)[first_index - 1] if first_index else None, limits=limits,
                                   walker_factory=factory)
    finally:
        if factory is not None:
            factory.flush()
        if steer_log is not None:
            steer_log.close()
    result = walked.result
    io.record("result", {"outcome": result.outcome, "message": result.message, "position": result.position,
                         "attempted": result.attempted, "confirmed": result.confirmed, "resumes": walked.resumes,
                         "refusal": walked.refusal, "transient": result.transient,
                         "late_reasserts": walked.late_reasserts, "stuck": walked.stuck,
                         "float_classes": walked.float_classes}, None)
    if stopping(rt):
        return False
    captured = capture_after(rt, io)
    if stopping(rt):
        return False
    where = "" if result.position is None else f"，最后位置 ({result.position[0]:.1f}, {result.position[1]:.1f})"
    resumed = route_resume.report(walked)
    refusal = f"（没有再接着走：{walked.refusal}）" if walked.refusal else ""
    announce(rt, f"{number} 号路线第 {first_index}–{last} 个点：{result.message}{refusal}（最后一段发出 {result.attempted} 步，完成 "
                 f"{result.confirmed} 步{where}；之后截图 {captured} 张）{resumed}"
                 + (f"（漂浮上限 {cap} 秒，开发用）" if cap is not None else "")
                 + ("（地面腿转向推动，开发用）" if steer == "chain" else ""))
    return bool(result.ok)


def capture_after(rt, io) -> int:
    """CAPTURES frames AFTER_GAP_S apart, UID-masked, recorded; no recognition, no input. The count saved."""
    from android.session import masked_frame
    from diagnostics import save_image
    saved = 0
    for index in range(CAPTURES):
        if stopping(rt):
            break
        frame = rt._fresh_device_frame()
        if frame is not None:
            name = save_image(io.folder / f"after-{index:02d}.png", masked_frame(frame)).name
            io.record("after", {"index": index, "file": name}, None)
            saved += 1
        time.sleep(AFTER_GAP_S)
    return saved
