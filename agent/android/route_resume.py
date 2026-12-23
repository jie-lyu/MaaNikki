"""A crystal route walked with the bounded resume (orchestrator 2026-12-10, decision 2).

The walker (android.move.Walker) stops on anything it is not sure of. A stop of a *transient* class (WalkResult.transient,
move.TRANSIENT_STOPS: a wait that ran out: pickup notices, the 星忆晶树 notice, a landing not recognised within its wait,
the HUD not exposed within its wait, a text-class re-capture exhausted, a decision expired three times) may be resumed
by the task itself, at most RESUMES_MAX times per run; a decision expired three times ("stale": nothing was sent, the
frames older than move.MAX_DECISION_AGE_S at the contact's last check) has its own count, at most STALE_RESUMES_MAX
per run, not counted in RESUMES_MAX (risk 542: two whole route-3 walks of 12-10 afternoon resumed 4 times each so):

1. wait up to RESUME_HUD_WAIT_S for a clean open-world frame (move.classify: a move kind; a transition, the tree notice
   or a blank capture waited through; anything else, a dialogue, a scene, a stop screen or an unknown screen: final);
2. a confident minimap fix on it (reliable, no ridge reading) hinted with where the walk stopped, and no farther than
   move.REFIX_SHIFT_U from it (no input went out since the stop; risk 561: after a step whose look stopped, where the
   character stopped is that step's modelled end, walk_position.LookPosition.stood, not the fix before the step); after
   a landing that was not recognised, instead on the far side of the flight within the walker's landing band (along
   within the model's tolerance, sideways at most move.FLOAT_SIDE_U). After a stale stop only (risk 546: nothing was
   sent since its last decision frame, so the character stands where that frame's fix put it), a reading refused solely
   for its ridge (risk 501) is accepted as its outside-cone candidate when that agrees with the stop's last decision fix
   (stale_ridge_fix);
3. the nearest point ahead (resume_point): the end point of the nearest route segment among the next RESUME_LOOKAHEAD
   from the goal the walk was heading for, the character within RESUME_RADIUS_U of that segment. A float point not yet
   flown is reached from its take-off point (the point before it, which the character must stand within
   RESUME_RADIUS_U of); a float point already flown is walked to as a plain point (never a second float);
4. a new walk from there (the same walker rules, its own first look and first trusted fix, the start radius from the
   resume fix to that point plus RESUME_START_SLACK_U), within the route's remaining time.

Every resume is logged with its reason and returned for the report to the user. Every other stop is final (a dialogue,
scene or unknown screen that persists, a stop screen, the account or focus changing, the game's process changing, a far
bar under 200 m, the position plausibility failing, three steps without movement, a refusal). A user stop ends at once.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
import math
import time

from android.account_paths import record_path

RESUMES_MAX = 5
STALE_CLASS = "stale"
STALE_RESUMES_MAX = 8
RESUME_HUD_WAIT_S = 10.0
RESUME_RADIUS_U = 3.0  # as walk=N:K-M (crystal_walk.MID_START_RADIUS)
RESUME_LOOKAHEAD = 3
RESUME_START_SLACK_U = 1.0
STALE_AGREE_U = 1.0  # risk 546: a stale stop's ridge reading within this of its last decision fix
POLL_S = 0.4


@dataclass
class RouteWalk:
    result: object  # the last walk's move.WalkResult
    resumes: list = field(default_factory=list)  # {"reason", "class", "message", "at", "point"}
    refusal: str = ""  # why the last transient stop was not resumed ("" when none)
    late_reasserts: list = field(default_factory=list)  # gesture.LATE_REASSERTS entries of this route's walks
    stuck: dict | None = None  # {"point", "position"}: the take-off point a stuck stop came at (move.STUCK_STALLS)
    float_classes: list = field(default_factory=list)  # every landed float's move.float_class entry, route numbering

    @property
    def ok(self) -> bool:
        return bool(self.result.ok)


def _segment_distance(p, a, b) -> float:
    ax, ay, bx, by = a[0], a[1], b[0], b[1]
    dx, dy = bx - ax, by - ay
    length = dx * dx + dy * dy
    t = 0.0 if length == 0 else max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / length))
    return math.dist(p, (ax + t * dx, ay + t * dy))


def resume_point(goals, here, heading_for, floated):
    """``(index, goals_from_there)`` of the nearest point ahead for a character at ``here`` whose walk was heading for
    goal ``heading_for`` (``floated``: the float goals already flown, absolute indices); or ``(None, why)``."""
    best = None
    last = min(len(goals) - 1, heading_for + RESUME_LOOKAHEAD)
    for index in range(max(heading_for, 0), last + 1):
        start = (goals[index - 1].x, goals[index - 1].y) if index > 0 else (goals[index].x, goals[index].y)
        distance = _segment_distance(here, start, (goals[index].x, goals[index].y))
        if best is None or distance < best[1]:
            best = (index, distance)
    if best is None or best[1] > RESUME_RADIUS_U:
        return None, f"离路线超过 {RESUME_RADIUS_U:.0f} 单位"
    index = best[0]
    goal = goals[index]
    if goal.jump and goal.jump_mode == "float" and index not in floated:
        takeoff = goals[index - 1] if index > 0 else None
        if takeoff is None or takeoff.jump or math.dist(here, (takeoff.x, takeoff.y)) > RESUME_RADIUS_U:
            return None, f"下一个点是漂浮点，人不在起跳点 {RESUME_RADIUS_U:.0f} 单位以内"
        return index - 1, list(goals[index - 1:])
    if goal.jump:  # a float already flown (walked to as a plain point), or a single hop's point (its hop is not redone)
        return index, [replace(goal, jump=False, jump_mode="")] + list(goals[index + 1:])
    return index, list(goals[index:])


def in_landing_band(flight, here) -> bool:
    """``here`` on the far side of ``flight`` (WalkResult.flight) within the walker's landing band."""
    from android import move
    predicted = float(flight["predicted"])
    along, side = move.flight_offsets(tuple(flight["takeoff"]), float(flight["bearing"]), here)
    tolerance = max(move.FLOAT_ALONG_MIN_U, move.FLOAT_ALONG_FRACTION * predicted)
    return predicted - tolerance <= along <= predicted + tolerance and side <= move.FLOAT_SIDE_U


def stale_ridge_fix(fix, decided):
    """Risk 546: a ridge reading (refused by clean_fix for its ridge alone: the position was trusted before the ridge
    check) resolved as the walker resolves one (move.Walker._on_ridge: its outside-cone candidate), when ``decided``,
    a stale stop's last decision fix, agrees with it: the same position method, at most STALE_AGREE_U apart, both
    reliable at minimap.SCORE_FLOOR. None otherwise."""
    from android import minimap, move
    candidate = getattr(fix, "ridge_candidate", None)
    if decided is None or getattr(fix, "ridge", None) is None or candidate is None:
        return None
    if not fix.score >= minimap.SCORE_FLOOR:  # the reading's own match, before the ridge check
        return None
    resolved = replace(fix, x=float(candidate[0]), y=float(candidate[1]), score=float(candidate[2]), reliable=True,
                       method=move.RIDGE_METHOD)
    if getattr(decided, "method", None) != resolved.method or not getattr(decided, "reliable", False):
        return None
    if not (resolved.score >= minimap.SCORE_FLOOR and float(decided.score) >= minimap.SCORE_FLOOR):
        return None
    if math.dist((resolved.x, resolved.y), (float(decided.x), float(decided.y))) > STALE_AGREE_U:
        return None
    return resolved


def clean_fix(io, reader, hint, *, clock=time.monotonic, decided=None):
    """``(fix, None)``: a confident fix on the first clean open-world frame within RESUME_HUD_WAIT_S (hinted with
    ``hint``); ``(None, why)`` otherwise (``why`` "" when a stop was requested). ``decided``: a stale stop's last
    decision fix, with which a ridge reading may still be accepted (stale_ridge_fix; the returned fix then keeps its
    ``ridge``)."""
    from android import move
    since = clock()
    while True:
        if io.stopped():
            return None, ""
        obs = io.observe()
        if obs is None:
            return None, ""
        obs = move.joystick_wait(obs)
        if obs.kind in move.MOVE_KINDS:
            if not reader.present(obs.frame):
                return None, "小地图没有认出来"
            fix = reader.fix(obs.frame, hint, move.FIRST_FIX_RADIUS)
            agreed = stale_ridge_fix(fix, decided)
            if agreed is not None:
                return agreed, None
            if getattr(fix, "ridge", None) is not None or not fix.reliable:
                return None, "小地图上的位置认不可靠"
            return fix, None
        if obs.kind not in ("blank", move.TRANSITION, move.NOTICE):
            return None, f"画面不是大世界（{obs.reason or '认不出的画面'}）"
        if clock() - since >= RESUME_HUD_WAIT_S:
            return None, f"{RESUME_HUD_WAIT_S:.0f} 秒内没有等到干净的大世界画面"
        if not io.pause(POLL_S):
            return None, ""


class _RouteNudges:
    """A walker's short steps per float point (Walker._nudges, by its own goal index) kept in route numbering, so a walk
    resumed from the same take-off point goes on with that point's budget instead of a new one (risk 563)."""

    def __init__(self, shared, offset):
        self.shared, self.offset = shared, offset

    def get(self, index, default=None):
        return self.shared.get(self.offset + index, default)

    def __getitem__(self, index):
        return self.shared[self.offset + index]

    def __setitem__(self, index, value):
        self.shared[self.offset + index] = value


def walk(io, reader, goals, hint, timeout, *, start_radius=None, map_id=None, allow_float=True,
         clock=time.monotonic, walker_factory=None, log=None, numbered_from=0, before=None, limits=None) -> RouteWalk:
    """Walk ``goals`` from ``hint`` within ``timeout`` seconds, resuming after transient stops (the module's
    docstring). ``numbered_from``: the route's number of ``goals[0]`` (a cut route), for the logs and the report. The walkers are ``move.Walker(io, reader, allow_jump=True,
    allow_float=allow_float, map_id=map_id, limits=limits)`` (every resume's too) unless ``walker_factory`` builds them. ``before``: the route point before ``goals[0]`` (a cut route), the arrival segment of a take-off point at goals[0] (move.STUCK_STALLS).
    Every point reported is the goal's route number (_point_at), a stop point "after N" (``"after": True``)."""
    from android import gesture, move
    numbers = [(numbered_from + i if g.number is None else g.number, g.after) for i, g in enumerate(goals)]  # reports only
    log = log or (lambda text: io.log(text))
    deadline = clock() + timeout
    seen = len(gesture.LATE_REASSERTS)

    def done(result, resumes, refusal=""):
        stuck = None
        if str(result.message).startswith((move.STUCK_STOP, move.STUCK_TURN_STOP)) and result.goal is not None:
            stuck = {**_point_at(numbers, offset + result.goal - 1, numbered_from), "position": result.position}
        return RouteWalk(result, resumes, refusal, [dict(entry) for entry in gesture.LATE_REASSERTS[seen:]], stuck,
                         classes)

    def walker(start_index):
        made = make()
        made.arrival_from = goals[start_index - 1] if start_index > 0 else before
        made._nudges = _RouteNudges(nudged, start_index)  # one budget per float point across resumes (risk 563)
        return made

    def walked(start_index, made, *args, **kwargs):
        try:
            return made.walk(*args, **kwargs)
        finally:  # the floats it landed, whatever ended it (route numbering); where it stood (risk 561)
            stood[0] = _stood(made)
            entries = getattr(made, "float_classes", None)
            classes.extend({**entry, **_point_at(numbers, start_index + int(entry["point"]), numbered_from)}
                           for entry in (entries if isinstance(entries, list) else ()))
    make = walker_factory or (lambda: move.Walker(io, reader, clock=clock, allow_jump=True, allow_float=allow_float,
                                                  map_id=map_id, limits=limits))
    offset, floated, resumes, classes, stood, nudged = 0, set(), [], [], [None], {}
    result = walked(0, walker(0), goals, hint, timeout, start_radius=start_radius)
    while True:
        floated |= {offset + index for index in result.floated}
        if result.ok or not result.transient or result.outcome == "stopped" or io.stopped():
            return done(result, resumes)
        reason = move.TRANSIENT_STOPS.get(result.transient, result.transient)
        heading_for = offset + (result.goal or 0)
        stale, other = resume_counts(resumes)
        if result.transient == STALE_CLASS and stale >= STALE_RESUMES_MAX:
            return done(result, resumes, f"因为判断用时太长已经接着走了 {STALE_RESUMES_MAX} 次（每次运行最多 "
                                         f"{STALE_RESUMES_MAX} 次）")
        if result.transient != STALE_CLASS and other >= RESUMES_MAX:
            return done(result, resumes, f"已经接着走了 {RESUMES_MAX} 次（每次运行最多 {RESUMES_MAX} 次，"
                                         f"判断用时太长的另算）")
        last = stood[0] or result.position or hint  # risk 561: a step's modelled end when its look stopped
        decided = result.decided_fix if result.transient == STALE_CLASS else None
        fix, why = clean_fix(io, reader, last, clock=clock, decided=decided)
        if fix is None:
            return done(result, resumes, why)
        by_ridge = getattr(fix, "ridge", None) is not None  # only stale_ridge_fix returns one (risk 546)
        here = (fix.x, fix.y)
        if result.transient == "landing" and result.flight is not None:
            if not in_landing_band(result.flight, here):
                return done(result, resumes, "漂浮之后没有认出落地，位置不在落地范围内")
            heading_for = offset + int(result.flight["index"])
            floated.add(heading_for)
        elif math.dist(here, last) > move.REFIX_SHIFT_U:
            io.log(f"resume refused: fix {_logged(fix)} {math.dist(here, last):.2f} u from {last}", detail=True)
            return done(result, resumes, f"停下以后位置变了 {math.dist(here, last):.1f} 单位")
        index, rest = resume_point(goals, here, heading_for, floated)
        if index is None:
            return done(result, resumes, rest)
        if (remaining := deadline - clock()) <= 0:
            return done(result, resumes, "路线的时间用完了")
        resumes.append({"class": result.transient, "reason": reason, "message": result.message,
                        "position": [round(here[0], 2), round(here[1], 2)], **_point_at(numbers, index, numbered_from),
                        "fix": _logged(fix), **({"stale_ridge": _logged(decided)} if by_ridge else {})})
        log(f"第 {len(resumes)} 次接着走（{reason}）：从{_text(resumes[-1])}继续。")
        io.log(f"resume {len(resumes)} fix {_logged(fix)}"
               + (f" (risk 546: ridge reading agreed with the stale stop's last decision fix {_logged(decided)})"
                  if by_ridge else ""), detail=True)
        offset = index
        radius = math.dist(here, (rest[0].x, rest[0].y)) + RESUME_START_SLACK_U
        result = walked(index, walker(index), rest, here, remaining, start_radius=radius)  # flown floats: plain in ``rest``


def _stood(walker):
    """Where ``walker``'s walk stopped (risk 561: walk_position.LookPosition.stood); None without it (a stand-in)."""
    stood = getattr(getattr(walker, "pos", None), "stood", None)
    return stood() if callable(stood) else None


def _point_at(numbers, index, first) -> dict:
    """Goal ``index``'s route point for the records (``numbers``: each goal's (route number, after), the goals given
    to the walker unchanged): {"point": N}, a stop point after N {"point": N, "after": True}; one before the first goal
    (``before``): first - 1."""
    if not 0 <= index < len(numbers):
        return {"point": first + index}
    number, after = numbers[index]
    return {"point": number, "after": True} if after else {"point": number}


def _text(entry) -> str:
    """An entry's route point for the user (walk_routes.point_text)."""
    from android.walk_routes import point_text
    return point_text(entry["point"], entry.get("after", False))


def _logged(fix):
    """A fix as its log dict (minimap.Fix.log), or its position when it has none."""
    if fix is None:
        return None
    if callable(getattr(fix, "log", None)):
        return fix.log()
    return {"x": round(float(fix.x), 2), "y": round(float(fix.y), 2)}


def class_summary(classes) -> str:
    """The floats' classes for the user (Chinese, move.FLOAT_CLASSES), "" without floats."""
    from android import move
    if not classes:
        return ""
    counted = {kind: sum(1 for entry in classes if entry['class'] == kind) for kind in move.FLOAT_CLASSES}
    counts = "、".join(f"{label} {counted[kind]}" for kind, label in move.FLOAT_CLASSES.items()
                      if kind != "very_short" or counted[kind])  # risk 544: named only when it happened
    return f"漂浮 {len(classes)} 次：{counts}。"


CLASS_RECORD = "float_classes.json"  # per game account: account.record_path
CLASS_RECORD_MAX = 500  # the newest flights kept


def record_classes(root, key, route_id, classes, *, now=None) -> int:
    """Append ``classes`` (one route walk's floats) to the game account ``key``'s local record in the data directory
    ``root`` (config/android/accounts/<key>/float_classes.json; the newest CLASS_RECORD_MAX kept); how many were
    written. Nothing is decided on it; a record that cannot be read is started again."""
    import json
    from datetime import datetime
    if not classes:
        return 0
    path = record_path(root, key, CLASS_RECORD)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        flights = list(data["flights"]) if data.get("account") == key else []
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        flights = []
    stamp = (now or datetime.now().astimezone()).isoformat(timespec="seconds")
    flights += [{"time": stamp, "route": route_id, **entry} for entry in classes]
    data = {"schema_version": 1, "scope": "android_game_account", "account": key, "flights": flights[-CLASS_RECORD_MAX:]}
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    temporary.replace(path)
    return len(classes)


def resume_counts(resumes) -> tuple:
    """(stale resumes, every other resume) of ``resumes`` (risk 542: two separate bounds)."""
    stale = sum(entry.get("class") == STALE_CLASS for entry in resumes)
    return stale, len(resumes) - stale


def report(route_walk) -> str:
    """The floats' classes, the resumes and a stuck stop's place for the user (Chinese), "" when none."""
    text = class_summary(getattr(route_walk, "float_classes", None))
    if route_walk.resumes:
        reasons = "；".join(f"{entry['reason']}（{_text(entry)}）" for entry in route_walk.resumes)
        stale, other = resume_counts(route_walk.resumes)
        text += (f"途中自动接着走了 {len(route_walk.resumes)} 次：{reasons}。其中判断用时太长的 {stale} 次"
                 f"（上限 {STALE_RESUMES_MAX} 次），其他的 {other} 次（上限 {RESUMES_MAX} 次）。")
    stuck = getattr(route_walk, "stuck", None)
    if stuck:
        where = stuck["position"]
        place = f"，坐标 ({where[0]:.1f}, {where[1]:.1f})" if where else ""
        text += f"卡住的地方：{_text(stuck)}（漂浮的起跳点）附近{place}。"
    return text
