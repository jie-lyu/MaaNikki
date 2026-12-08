"""Dev-only partial walk of one 星海 crystal route (walking lead 44; the orchestrator's decision 4 of 2026-12-08, the
first real float): MaaNikki_AndroidCrystalRoute --option walk=N:M walks route N's points 0..M (upstream's route data,
android.move.route_goals, cut after point M) with the walker's own rules, then only captures frames. No bell, no map,
no markers, no teleport, nothing recorded per account.

The start: wherever the character stands; the walker's first trusted fix must lie within the route's start radius of
point 0 (otherwise nothing is sent), so the caller puts the character there first (route 2: 无界枢纽). The cut route
must pass android.move.float_plan (every float point fits the model from the point before it) before anything is
sent; jumps (single hops) and floats are allowed, as the full route would ask. A stop of the walk (a prompt, a
dialogue, a structure, an implausible landing) is the walker's own and leaves the character where it stopped.
After the walk, unless it was stopped by the user, CAPTURES frames are saved (UID-masked) AFTER_GAP_S apart, and the
result says where the walk ended.
"""
from __future__ import annotations

from datetime import datetime
import re
import time

from android.teleport import announce, say, stopping

ROUTES = range(1, 9)  # xinghai_crystal_1 .. _8
CAPTURES = 4
AFTER_GAP_S = 0.5
_SPEC = re.compile(r"^\s*(\d{1,2})\s*:\s*(\d{1,3})\s*$")


def parse(value) -> tuple[int, int]:
    """``(route, last)`` from "N:M"; ValueError (Chinese) unless N is a crystal route and M at least 1."""
    match = _SPEC.match(str(value or ""))
    if not match:
        raise ValueError("walk 的格式是 路线号:最后一个点（例如 2:12）")
    route, last = int(match.group(1)), int(match.group(2))
    if route not in ROUTES:
        raise ValueError(f"walk 的路线号 {route} 不是 1–8")
    if last < 1:
        raise ValueError("walk 的最后一个点至少是 1")
    return route, last


def goals_for(route, last):
    """The route's goals 0..``last``; ValueError when the route has no point ``last``; the float plan's refusal
    (NavigationError) when a float point of the cut does not fit."""
    from navigation.models import NavigationError
    from android.move import float_plan, route_goals
    goals = route_goals(route)
    if last >= len(goals):
        raise ValueError(f"walk 的最后一个点 {last} 超出路线（共 {len(goals)} 个点，从 0 数）")
    goals = goals[:last + 1]
    refusal = float_plan(goals)
    if refusal:
        raise NavigationError(refusal)
    return goals


def run(rt, value) -> bool:
    """The partial walk; True when the walker arrived at point M (the captures after it are evidence only)."""
    from navigation.models import NavigationError, load_route
    from android.paths import RESOURCE_ROOT, android_output_dir
    try:
        number, last = parse(value)
        route = load_route(RESOURCE_ROOT / "resource", f"xinghai_crystal_{number}")
        if route is None or route.map_id != "starsea":
            raise NavigationError(f"读不出 {number} 号星光结晶路线，没有开始。")
        goals = goals_for(route, last)
    except (ValueError, NavigationError) as error:
        rt.log(f"结晶路线分段走（开发用）：{error}，没有执行。")
        return False
    say(rt, f"结晶路线分段走（开发用）：{number} 号路线第 0–{last} 个点，走完只截图；不按铃、不开地图、不传送。")
    from android.minimap import MinimapReader
    from android.move import Walker
    from android.walk_probe import DiagnosticIo
    folder = android_output_dir("android_route", datetime.now().strftime("%Y%m%d-%H%M%S"))
    io = DiagnosticIo(rt, folder)
    first = goals[0]
    io.record("start", {"route": route.id, "last": last, "points": len(goals), "start_radius": route.start_radius,
                        "timeout": route.timeout}, None)
    walker = Walker(io, MinimapReader(route.map_id), allow_jump=True, allow_float=True, map_id=route.map_id)
    result = walker.walk(goals, (first.x, first.y), route.timeout, start_radius=route.start_radius)
    io.record("result", {"outcome": result.outcome, "message": result.message, "position": result.position,
                         "attempted": result.attempted, "confirmed": result.confirmed}, None)
    if stopping(rt):
        return False
    captured = capture_after(rt, io)
    if stopping(rt):
        return False
    where = "" if result.position is None else f"，最后位置 ({result.position[0]:.1f}, {result.position[1]:.1f})"
    announce(rt, f"{number} 号路线第 0–{last} 个点：{result.message}（发出 {result.attempted} 步，完成 "
                 f"{result.confirmed} 步{where}；之后截图 {captured} 张）")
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
