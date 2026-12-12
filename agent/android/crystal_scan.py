"""Dev-only: the crystals task's first looks on the phone (walking track, lead 36; orchestrator 2026-12-07 14:3x,
sessions (a) and (b) of the route-choice plan). Reached only through the runner-only crystal-route entry with
``--option scan=card|bell|choose|zoom`` (android.crystal_route.run hands over before anything of the route runs), so the same
switch and gates hold (android.dev_actions).

scan=card, session (a): the account told from the HUD; the map opened by its minimap tap (Teleport.open_map, the map
flow's rules); its first frame must be the map itself showing the 星海 card (read only: nothing selects a region, Codex
l36-r1 finding 3; anything else stops there, the map left by its back arrow when it is the map page); the card read on
two agreeing frames (Teleport.card); its counters reported (星之魄 n/3, 星光结晶 n/30, 星光微尘 n/100 once the day's
bell has rung); the card frame kept (both UID areas masked); the map left by its back arrow. No bell, no teleport, no
other tap. A start on the map page (a scan stopped mid-way leaves it open; the account is told from the open world
only) refuses at once with what to do, nothing tapped (finding 4).

scan=bell, session (b): as (a), then only when the card reads "rung" with 星之魄 under 3: the map left; only at 无界枢纽
(within crystal_route.AT_POINT_U by the minimap fix; elsewhere it stops, no teleport) ONE further bell press through
crystal_route.Run.ring(extra=True) (the crystals task's further press: the per-account, per-game-day count recorded
before it is handed over, at most EXTRA_PER_DAY a day, the bell's template and the walker's frame rules as for every
press); right after the press's confirmed lift the map opened again, zoomed to the maximum ("+" only), then frames
only, every SCAN_INTERVAL_S or as fast as they come, for SCAN_S, each saved masked with its time after the lift; then
the back arrow. Nothing on the map is tapped but "+" and the back arrow; no marker, no edge indicator, no pillar.
Every frame judged between the lift and the map (the open world's observations and the map flow's captures) is
logged with its class and its time after the lift (the orchestrator asked for the classes this time). Everything
goes to DATA_ROOT/logs/android/android_scan/<time>/scan.jsonl.

scan=choose, session (c) (walking lead 41; the plan and decisions in «走路线：第三十六任»): the crystals task's whole route
choice, no route walked. As (a), the card read first: 星之魄 3/3 ends here ("already", nothing pressed). Only at 无界枢纽
(no teleport here either). Then bells under the bell rule, each followed at once by the map (android.crystal_markers):
- the day's first press when the card read "not rung" (the ordinary first press, its own record and rules): its
  cinematic hides the HUD (device 12-08, lead 42), so no scan follows it: the open world waited for (cinematic), the
  map's first frame logged for measurement only, the card read (星之魄 3/3 ends here), the map left; every scanning
  press is a further press (Run.ring(extra=True): the card read "rung" with 星之魄 under 3 after the previous bell);
- at most one bell per map view (crystal_markers.VIEWS: the view each bell's drags go toward, chosen from the edge
  indicators of its first frame, crystal_markers.steer; the view the map opens on is read on every bell), at most
  EXTRA_PER_RUN further presses a run and the record's EXTRA_PER_DAY a game day;
- after each lift, until crystal_markers.VISIBLE_S: every map frame's star hits classified (marker, edge indicator,
  uncertain, fixed control), its pose located (android.teleport: the whole-map match, or the prediction after a
  drag), markers turned into map coordinates and merged; while the markers are incomplete and the time left still
  allows a drag and a frame after it, at most DRAGS_PER_BELL drags toward the bell's view (Teleport.send with the
  map flow's two-frame rule; both ends on blank terrain, clear of every star hit and of the card and controls,
  guarded by OCR); edge indicators and markers are never tapped;
- a view counts as served only once a drag toward it went out (a bell with no time for a drag leaves it open);
- after the markers faded the card read again (星之魄: how many markers are still out; unreadable after a drag: the
  count read before is kept, the game day checked by the clock), then the outcome: all of them
  and a route within crystal_markers.SELECT_MAX ("selected"); fewer but at least two and a route ("partial",
  upstream's fallback); none while every route point was seen ("nothing"); else another bell toward a view not yet
  served, or "incomplete".
scan=choose since walking lead 50 (SCAN_ZOOMED; the orchestrator 12-10 03:1x): after the card (and the day's first press,
at the hub, a teleport there first when the character is elsewhere: the not-rung card asks for 流转之枢), Scan.zoomed: a
teleport to crystal_markers.SCAN_POINT, the map set to the lowest level there, ONE further press at that point, the map
read for the whole window at that level (crystal_markers.classify band=False: every route lies inside the view, so a
star by the edge without the ring is a marker), a drag only toward route points the view does not show while markers
are missing; the card read again and the outcome reported. The views-and-drags scan above is the SCAN_ZOOMED False path.
The product's choice only (risk 549, the travel): a first map frame showing another region of an open-world map is
switched to 星海 (Teleport.region) before the card is read; unless the card reads 星之魄 3/3 (the map left, nothing
moved), the character is teleported from that map to 无界枢纽 (Teleport.transport with the region it came from: the far
bar's linkage and the longer arrival bound), its arrival checked at the hub before the day's first press as before;
never a second teleport there.

scan=zoom (walking lead 50; the orchestrator 12-10 02:20): the zoom levels measured, no bell. As (a) up to the map
(account, the map's first frame the 星海 card); the opening zoom bar logged; ZOOM_FRAMES frames kept at each level:
the level it opened on, the maximum (Teleport.zoom, "+" only), then after each of ZOOM_OUT_TAPS taps on "−"
(Teleport.zoom_out: one tap a call, decided and confirmed like every map tap, seen to move the bar); every kept frame's
star hits logged (crystal_markers.classify, for the icons' sizes); the map left by its back arrow; opened again, its
first frame's zoom bar logged (does the map keep its zoom between openings?) and kept; Teleport.zoom back to the maximum
(at most two "+" taps, each seen to take effect); the map left. Nothing on the map is tapped but "−", "+" and the back
arrow. The scales are fitted offline on the kept frames.

scan=view (walking lead 50): the scan's view prepared and checked, no bell. As (a) up to the map; the scan level set
(scan_level: the maximum by Teleport.zoom, then crystal_markers.SCAN_OUT_TAPS taps on "−"; nothing when the bar already
shows it); the frame located at crystal_markers.SCAN_SCALE; one drag (at most) bringing crystal_markers.SCAN_CENTRE to
the screen's middle (prepare_view: the scan's drag rules, both ends on blank terrain clear of every star hit, guarded);
the map left; opened again and its first frame located: does the map keep the dragged view between openings? Then the
maximum again (Teleport.zoom) and the map left. Nothing on the map is tapped but "−", "+" and the back arrow; the drag
is the only other map input.

scan=leave (walking lead 50): a scan stopped on the map page leaves it open (the next start refuses there); this closes
it: only when a fresh frame is the map page itself (titled exactly 地图, its zoom bar, nothing over it), one tap on its
back arrow (Teleport.leave: decided and confirmed, guarded; the open world after it checked); anything else stops
with nothing tapped.

The chosen route's floats are checked as the walker would (android.move.float_plan); a refusal is reported (nothing of
the route runs in this mode anyway). The map is left by its back arrow. Nothing on the map is tapped but "+" and the
back arrow; the drags are the only other map input.
"""
from __future__ import annotations

from datetime import datetime
import json
import math
import time

SCAN_S = 20.0
SCAN_INTERVAL_S = 0.6
MODES = ("card", "bell", "choose", "zoom", "view", "leave")
ZOOM_FRAMES = 3  # scan=zoom: frames kept at each zoom level (the scale fitted offline on them)
ZOOM_OUT_TAPS = 2  # scan=zoom: "−" taps from the maximum (星海's three levels: the map survey 2026-11-26)
DRAGS_PER_BELL = 2
CHOICE_LINE = "marker_frame"  # scan.jsonl kind of a counted map frame in scan=choose
DRAG_DELAY_S = 0.5  # after a drag's lift before the next frame (Teleport.send's pause; the drag holds still 300 ms first)
SOUL_TOTAL = 3  # 星之魄's n/3 on the rung card
MARKER_RECORD = "crystal_markers.jsonl"  # per game account (android.account.record_path): one line per scan with markers
# The day's first press plays a cinematic with the HUD hidden (device 12-08 18:25, lead 42: 0.55 s after the lift a sky
# of flying stars, no HUD; the HUD was back within a minute): waited through without input up to this long.
CINEMATIC_WAIT_S = 90.0
# scan=choose only: further presses a game day for development sessions (the orchestrator 12-08 19:1x: the product's
# three a day are prudence, not the game's limit; one per view and EXTRA_PER_RUN a run are unchanged)
DEV_EXTRA_PER_DAY = 6
CINEMATIC_HUD_FRAMES = 2  # frames in a row read as the open world before the wait ends
# scan=choose reads the markers at the map's lowest zoom level standing on crystal_markers.SCAN_POINT (walking lead 50;
# the orchestrator 12-10 03:1x): the map reopens centred on the character and keeps only its zoom (device 12-10 02:46,
# 03:02), so the character is put where the one view shows the routes and no drag is needed (Scan.zoomed).
SCAN_ZOOMED = True
# The product's travel to 星海 (risk 549, the maintainer 12-11 「传送得加上吧」): the map opened from another region is
# switched to 星海 by Teleport.region (the card's title, 星海 in 地图切换, a province's collapse arrow; nothing else in
# that list, no scrolling) only from a region card read positively as a known region of an open-world map
# (far_bar.region_map: not 星海, not 家园); anything else stops with TRAVEL_REFUSED.
TRAVEL_REFUSED = ("打开的地图认不出是哪个地区（或者是家园），这里可能是家园、室内、副本或剧情里，不能从这里传送到星海；"
                  "请先回到大世界的地面上再开始")
TRAVEL_NEVER_FROM = ("starsea", "home")  # map ids (far_bar.region_map) the travel never switches from


def travel_region(shown) -> bool:
    """Whether a region card read as ``shown`` (teleport.region_card: positively a known region, else None) is one the
    product's travel switches from: a region of an open-world map other than 星海's and 家园's."""
    from android import far_bar
    where = far_bar.region_map(shown)
    return where is not None and where not in TRAVEL_NEVER_FROM


def souls(card):
    """星之魄's count on a rung card (its n of n/3), None when the card is not rung or the counter is missing."""
    if card is None or card.kind != "rung":
        return None
    return dict(card.counters).get(SOUL_TOTAL)


class Scan:
    def __init__(self, rt, folder, run=None):
        from android import crystal_route as cr
        self.rt, self.folder, self.cr = rt, folder, cr
        self.run = run if run is not None else cr.Run(rt)
        self.lift = None  # the bell press's confirmed lift (time.monotonic)
        self.count = 0
        self.outcome = None  # (kind, chosen route number or None) once choose decided (crystal_markers' outcome)
        self.last_card = None  # the last card read with its counters (rung): the crystals count before a walk
        self.travelled = None  # the region the product's first map showed before it was switched to 星海 (risk 549)
        folder.mkdir(parents=True, exist_ok=True)

    # -- records --

    def note(self, kind, **record):
        line = {"time": datetime.now().astimezone().isoformat(timespec="milliseconds"), "kind": kind,
                **({"after_lift": round(time.monotonic() - self.lift, 3)} if self.lift is not None else {}),
                **record}
        with (self.folder / "scan.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(line, ensure_ascii=False, default=str) + "\n")

    def keep(self, name, frame):
        """``frame`` saved with both UID areas masked; the file name, or None."""
        if frame is None:
            return None
        from android.session import masked_frame
        from diagnostics import save_image
        saved = save_image(self.folder / f"{self.count:03d}-{name}.png", masked_frame(frame))
        self.count += 1
        return getattr(saved, "name", None)

    def watch(self):
        """Log every frame the open world's io and the map flow judge from now on, with its class (and the time
        after the lift once there is one): wraps the io's observe and confirm_capture and the map's capture (nothing
        else changes)."""
        io, tp = self.run.io, self.run.map
        observe, capture = io.observe, tp.capture
        confirm = getattr(io, "confirm_capture", None)

        def confirmed():
            seen = confirm()
            self.note("confirm_capture", image=seen[2] is not None, valid=bool(seen[3]), touch_clear=bool(seen[4]))
            return seen
        if confirm is not None:
            io.confirm_capture = confirmed

        def observed():
            obs = observe()
            if obs is not None:
                self.note("observe", screen=obs.kind, reason=obs.reason or None)
            return obs

        def captured():
            look = capture()
            if look is not None:
                self.note("capture", state=look.state)
            return look
        io.observe, tp.capture = observed, captured

    # -- the card --

    def starsea_map(self, map_id, travel=False):
        """The map opened by its minimap tap; its first frame must be the map page itself with the 星海 card (read
        only, nothing selected); else stop with that frame (left by the back arrow first when it is the map page).
        ``travel`` (the product's first card, risk 549): a first frame of the map page whose card reads positively
        another region of an open-world map (travel_region) is switched to 星海 (Teleport.region, carried that
        frame) and ``self.travelled`` keeps the region it showed; any other card stops with TRAVEL_REFUSED, the map
        left by its back arrow. False when the run stopped."""
        from android.teleport import STARSEA, Stop, region_card, say
        entry = self.run.map.open_map(map_id)
        if entry is None:
            return False
        self.entry = entry
        self.note("map_entry", state=entry.state, frame=self.keep("entry", entry.frame))
        shown = region_card(entry.recognize) if entry.state == "map" else None
        if shown == STARSEA:
            return True
        if travel and entry.state == "map" and travel_region(shown):
            self.note("travel", shown=shown)
            say(self.rt, f"角色不在星海（地图上是「{shown}」）：把地图切换到星海，读完卡片后传送到无界枢纽。")
            if not self.run.map.region(STARSEA, entry):
                return False
            self.travelled = shown
            self.note("switched")
            return True
        if entry.state == "map":
            self.run.map.leave(map_unknown_ok=True)
        if travel:
            raise Stop(TRAVEL_REFUSED, [entry.frame])
        raise Stop("打开的地图不是显示星海卡片的地图页面，这次测量不切换地区，没有点别的", [entry.frame])

    def refuse_on_map(self):
        """A start on the map page (a scan stopped mid-way leaves it open): stop with what to do, nothing tapped."""
        from android.teleport import Stop
        look = self.run.map.capture()
        if look is not None and look.state in ("map", "menu", "panel"):
            raise Stop("开始时画面是地图页面（可能是上一次测量中途停下留下的）：请先点地图左上角的返回箭头回到大世界，"
                       "再开始；这次什么都没有点", [look.frame])

    def read_card(self, map_id=None, travel=False):
        if not self.starsea_map(map_id, travel):
            return None
        card = self.run.map.card()
        if card is None:
            return None
        self.note("card", card=card.kind, counters=[list(c) for c in card.counters], day=str(self.run.map.card_day),
                  frame=self.keep("card", self.run.map.card_frame))
        self.keep_card(card)
        return card

    def keep_card(self, card):
        if card is not None and card.kind == "rung":
            self.last_card = card

    def report_card(self, card):
        from android.teleport import announce
        if card.kind == "rung":
            counts = dict(card.counters)
            announce(self.rt, f"星海地图卡片：今天已召唤摇铃；星之魄 {counts.get(3)}/3，星光结晶 {counts.get(30)}/30，"
                              f"星光微尘 {counts.get(100)}/100。")
        else:
            announce(self.rt, "星海地图卡片：今天尚未召唤摇铃（卡片上没有计数）。")

    def card_only(self) -> bool:
        from android.teleport import stopping
        self.refuse_on_map()
        if not self.run.identify_account():
            return False
        card = self.read_card()
        if card is None:
            return False
        self.report_card(card)
        if self.run.map.leave() is None:
            return False
        self.note("left")
        return not stopping(self.rt)

    # -- one bell and the map after it --

    def bell(self) -> bool:
        from android.teleport import STARSEA_MAP, Stop, announce, say, stopping
        from android.move import BELL_RADIUS_PX
        cr = self.cr
        self.refuse_on_map()
        if not self.run.identify_account():
            return False
        card = self.read_card()
        if card is None:
            return False
        self.report_card(card)
        have = souls(card)
        if have is None:
            raise Stop("地图卡片没有读成「已召唤摇铃」（今天的第一次按铃还没有按），这一次不多按铃", [self.run.map.card_frame])
        if have >= SOUL_TOTAL:
            raise Stop("星之魄已经 3/3，今天的结晶已收集，不多按铃", [self.run.map.card_frame])
        day = self.run.map.card_day
        if self.run.map.leave() is None:
            return False
        hub = cr.checkpoint(cr.HUB)
        found = self.run.map.clean_hud("看是否在无界枢纽", STARSEA_MAP, (cr.BELL_POINT, BELL_RADIUS_PX), contact="bell")
        if found is None:
            return False
        if not self.run.at_point(found[0], hub):  # no teleport here (Codex l36-r1 finding 3): stop, nothing pressed
            raise Stop("小地图上的位置不在无界枢纽附近，这次测量不传送、不按铃", [found[0].frame])
        say(self.rt, "结晶标记测量：在无界枢纽多按一次铃（结晶任务的附加按铃，记在这个账号今天的记录里）。")
        self.watch()
        if not self.run.ring(hub, day, extra=True):
            return False
        self.lift = self.run.bell_lift
        self.note("bell_lift")
        if not self.starsea_map(STARSEA_MAP):
            return False
        if not self.run.map.zoom():
            return False
        self.note("zoomed")
        if not self.frames():
            return False
        if self.run.map.leave() is None:
            return False
        self.note("left")
        if not self.shots:  # no evidence: not a success (Codex l36-r1 finding 11)
            raise Stop("按铃后 20 秒里一张图都没有截到，这次测量没有结果", [])
        announce(self.rt, f"结晶标记测量：按铃后打开地图，截了 {self.shots} 张图（{SCAN_S:.0f} 秒），已返回大世界。")
        return not stopping(self.rt)

    def frames(self) -> bool:
        """Frames only for SCAN_S (no recognition, no input), each saved masked with its time after the lift."""
        start = time.monotonic()
        self.shots = 0
        while time.monotonic() - start < SCAN_S:
            if self.rt.stopped:
                return False
            asked = time.monotonic()
            frame = self.rt._fresh_device_frame()
            if frame is None:
                continue
            self.note("frame", requested=round(asked - self.lift, 3), file=self.keep("scan", frame))
            self.shots += 1
            rest = SCAN_INTERVAL_S - (time.monotonic() - asked)
            if rest > 0 and not self.rt.pause(rest):
                return False
        return True

    def cinematic(self) -> bool:
        """After the day's first press: frames only, no input, until CINEMATIC_HUD_FRAMES in a row read as the open
        world (move.MOVE_KINDS), at most CINEMATIC_WAIT_S; anything may show meanwhile (the cinematic, a timed
        event), nothing is tapped. Stop with the last frame when the time is over; False when the run stopped."""
        from android.move import MOVE_KINDS
        from android.teleport import STEP, Stop
        start, row, obs = time.monotonic(), 0, None
        while not self.rt.stopped:
            obs = self.run.io.observe()
            if obs is None:
                return False
            row = row + 1 if obs.kind in MOVE_KINDS else 0
            if row >= CINEMATIC_HUD_FRAMES:
                self.note("cinematic_over", seconds=round(time.monotonic() - start, 3))
                return True
            if time.monotonic() - start >= CINEMATIC_WAIT_S:
                raise Stop(f"今天第一次按铃之后 {CINEMATIC_WAIT_S:.0f} 秒大世界的界面没有回来，没有再操作",
                           [getattr(obs, "frame", None)])
            if not self.rt.pause(STEP):
                return False
        return False

    # -- scan=zoom: the zoom levels, no bell --

    def level(self, name):
        """ZOOM_FRAMES fresh map frames kept (masked) with the zoom bar's right end and their star hits logged."""
        from android import crystal_markers as cm
        from android.teleport import zoom_right
        star, ring = cm.templates()
        for index in range(ZOOM_FRAMES):
            found = self.run.map.map_frame("记录地图缩放")
            if found is None:
                return False
            frame = found[2]
            self.note("zoom_frame", level=name, index=index, right=zoom_right(frame),
                      hits=[hit.log() for hit in cm.classify(frame, star, ring)],
                      file=self.keep(f"zoom-{name}-{index}", frame))
            if not self.rt.pause(0.3):
                return False
        return True

    def zoom_levels(self) -> bool:
        from android.teleport import announce, stopping, zoom_right
        self.refuse_on_map()
        if not self.run.identify_account():
            return False
        if not self.starsea_map(None):
            return False
        opened = zoom_right(self.entry.frame)
        self.note("zoom_open", right=opened)
        if not self.level("opened") or not self.run.map.zoom() or not self.level("max"):
            return False
        rights = []
        for tap in range(ZOOM_OUT_TAPS):
            right = self.run.map.zoom_out()
            if right is None:
                return False
            rights.append(right)
            self.note("zoomed_out", tap=tap + 1, right=right)
            if not self.level(f"out{tap + 1}"):
                return False
        if self.run.map.leave() is None:
            return False
        self.note("left")
        if not self.starsea_map(None):
            return False
        again = zoom_right(self.entry.frame)
        self.note("zoom_reopen", right=again, kept=again == rights[-1])
        if not self.run.map.zoom() or not self.level("back"):
            return False
        if self.run.map.leave() is None:
            return False
        self.note("left")
        announce(self.rt, f"地图缩放测量：打开时缩放条右端 {opened}；缩小后 {'、'.join(map(str, rights))}；"
                          f"关图再打开是 {again}（{'保留了缩放' if again == rights[-1] else '没有保留缩放'}），"
                          "已放回最大并返回大世界。")
        return not stopping(self.rt)

    # -- the scan's zoom level and view --

    def scan_level(self, look=None):
        """The map at crystal_markers.SCAN_ZOOM_RIGHT: nothing when ``look`` (or a fresh map frame) already shows it;
        else the maximum (Teleport.zoom) and SCAN_OUT_TAPS taps on "−" (Teleport.zoom_out), the bar then read at the
        level or Stop. False when the run stopped."""
        from android import crystal_markers as cm
        from android.teleport import Stop, zoom_right
        if look is None:
            found = self.run.map.map_frame("设置地图缩放")
            if found is None:
                return False
            frame = found[2]
        else:
            frame = look.frame
        right = zoom_right(frame)
        if right is not None and abs(right - cm.SCAN_ZOOM_RIGHT) <= cm.ZOOM_RIGHT_TOLERANCE:
            self.note("scan_level", right=right, taps=0)
            return True
        if not self.run.map.zoom():
            return False
        for _tap in range(cm.SCAN_OUT_TAPS):
            right = self.run.map.zoom_out()
            if right is None:
                return False
        if abs(right - cm.SCAN_ZOOM_RIGHT) > cm.ZOOM_RIGHT_TOLERANCE:
            raise Stop(f"缩小地图后缩放条右端在 {right}，不是读结晶标记用的那一档（{cm.SCAN_ZOOM_RIGHT}）", [])
        self.note("scan_level", right=right, taps=cm.SCAN_OUT_TAPS)
        return True

    def scan_pose(self, frame, what, expected=None):
        from android import crystal_markers as cm
        return self.run.map.located(frame, what, expected, scale=cm.SCAN_SCALE)

    def prepare_view(self):
        """On the map at the scan level: SCAN_CENTRE brought within SCAN_CENTRE_PX of the screen's middle by at most
        one drag (crystal_markers.plan_drag on the located frame; decided and confirmed on two frames showing the
        same view, both ends on blank terrain and clear of every star hit, guarded). Returns the pose of the frame
        after it (the drag's prediction checked), or the first frame's when no drag was needed; None when the run
        stopped."""
        from android import crystal_markers as cm
        from android import pages
        from android.teleport import DRAG_GAIN, DRAG_HOLD_MS, DRAG_MS, MAP_TITLE, Stop, guard
        tp = self.run.map
        star, ring = cm.templates()
        found = tp.map_frame("准备读结晶标记的视图")
        if found is None:
            return None
        pose = self.scan_pose(found[2], "准备读结晶标记的视图")
        sx, sy = pose.to_screen(*cm.SCAN_CENTRE)
        self.note("view_before", pose=pose.log(), centre=[round(sx), round(sy)], file=self.keep("view-before", found[2]))
        if abs(sx - 640) <= cm.SCAN_CENTRE_PX and abs(sy - 360) <= cm.SCAN_CENTRE_PX:
            return pose
        hits = cm.classify(found[2], star, ring)
        plan = cm.plan_drag(tp.world.residual(found[2], pose), pose, cm.SCAN_CENTRE, hits)
        if plan is None:
            raise Stop("地图上找不到两端都是空白地形、离标记够远的拖动位置，没有拖动", [found[2]])
        begin, end = [list(point) for point in plan]

        def drag(seen, pose=pose, begin=begin, end=end):
            if seen.state != "map" or not pages.is_exactly(seen.screen, MAP_TITLE):
                return None
            here = tp.view_of(seen.frame, pose)
            if here is None:
                return None
            residual = tp.world.residual(seen.frame, here)
            near = cm.classify(seen.frame, star, ring)
            for point in (begin, end):
                if not cm.blank(residual, point) or any(math.dist(point, hit.centre) < cm.DRAG_CLEAR for hit in near):
                    return None
                guard(seen.recognize, [*point, 1, 1], seen.frame)
            return {"begin": begin, "end": end, "duration": DRAG_MS, "end_hold": DRAG_HOLD_MS}
        if not tp.send("拖动地图准备读结晶标记", drag, action="Swipe", delay=DRAG_DELAY_S):
            return None
        moves = ((end[0] - begin[0]) * DRAG_GAIN, (end[1] - begin[1]) * DRAG_GAIN)
        from dataclasses import replace
        expected = replace(pose, x=pose.x - moves[0] * pose.scale, y=pose.y - moves[1] * pose.scale)
        found = tp.map_frame("准备读结晶标记的视图")
        if found is None:
            return None
        after = self.scan_pose(found[2], "准备读结晶标记的视图", expected)
        sx, sy = after.to_screen(*cm.SCAN_CENTRE)
        self.note("view_after", begin=begin, end=end, expected=expected.log(), pose=after.log(),
                  centre=[round(sx), round(sy)], file=self.keep("view-after", found[2]))
        return after

    def view_check(self) -> bool:
        """scan=view (see the module docstring)."""
        from android.teleport import announce, stopping
        self.refuse_on_map()
        if not self.run.identify_account():
            return False
        if not self.starsea_map(None) or not self.scan_level():
            return False
        prepared = self.prepare_view()
        if prepared is None:
            return False
        if self.run.map.leave() is None:
            return False
        self.note("left")
        if not self.starsea_map(None):
            return False
        again = self.scan_pose(self.entry.frame, "再次打开地图")
        moved = math.hypot(again.x - prepared.x, again.y - prepared.y)
        self.note("view_reopen", pose=again.log(), prepared=prepared.log(), moved=round(moved, 1),
                  file=self.keep("view-reopen", self.entry.frame))
        if not self.run.map.zoom():
            return False
        if self.run.map.leave() is None:
            return False
        self.note("left")
        announce(self.rt, f"读结晶标记的视图：准备好的视图中心 ({prepared.x:.0f}, {prepared.y:.0f})，关图再打开是 "
                          f"({again.x:.0f}, {again.y:.0f})，相差 {moved:.0f} 地图单位；已放回最大并返回大世界。")
        return not stopping(self.rt)

    def leave_map(self) -> bool:
        """scan=leave (see the module docstring)."""
        from android.teleport import Stop, stopping
        look = self.run.map.capture()
        if look is None:
            return False
        if look.state != "map":
            raise Stop("画面不是地图页面，scan=leave 什么都没有点", [look.frame])
        if self.run.map.leave(map_unknown_ok=True) is None:
            return False
        self.note("left")
        return not stopping(self.rt)

    # -- scan=choose: the whole route choice --

    def choose(self, product=False) -> bool:
        """scan=choose (the module's docstring); ``product``: the crystals task's own run (android.crystal_route.Run.run,
        the orchestrator's decision 4 of 12-10): further presses under the product's day limit (crystal_route.EXTRA_PER_DAY)
        instead of the development allowance, and the account already identified by the caller. The outcome is kept
        in ``self.outcome``."""
        from android import crystal_markers as cm
        from android.teleport import STARSEA_MAP, Stop, announce, say, stopping
        from android.move import BELL_RADIUS_PX
        cr = self.cr
        if not product:  # the product's run refused a start on the map page itself, before anything else
            self.refuse_on_map()
        if not product and not self.run.identify_account():
            return False
        self.run.extra_per_day = cr.EXTRA_PER_DAY if product else DEV_EXTRA_PER_DAY
        routes = cm.load_routes()
        refusals = {number: cm.float_refusal(route) for number, route in routes}
        self.note("routes", refused={str(n): why for n, why in refusals.items() if why},
                  flyable=[n for n, why in refusals.items() if not why])
        card = self.read_card(travel=product)
        if card is None:
            return False
        self.report_card(card)
        have = souls(card)
        if have is not None and have >= SOUL_TOTAL:  # travelled or not: nothing moves, the map left where it opened
            self.note("outcome", outcome=cm.ALREADY)
            self.outcome = (cm.ALREADY, None)
            announce(self.rt, "结晶选路：星之魄已经 3/3，今天的结晶已收集，不按铃、不选路线。")
            return self.run.map.leave() is not None and not stopping(self.rt)
        day = self.run.map.card_day
        first = card.kind != "rung"  # the day's first press is still to come
        if first:
            cr.same_day(day, [self.run.map.card_frame])
            if self.run.record.attempt(day) is not None:
                raise Stop(cr.MANUAL, [self.run.map.card_frame])
        hub = cr.checkpoint(cr.HUB)
        if self.travelled is not None:  # risk 549: from the switched map straight to the hub, its card's region kept
            if self.run.map.transport(hub, start_region=self.travelled) is None:
                return False
            self.note("travel_arrived")
            if first:  # the arrival checked as before the first press; never a second teleport
                found = self.run.map.clean_hud("看是否在无界枢纽", STARSEA_MAP, (cr.BELL_POINT, BELL_RADIUS_PX),
                                               contact="bell")
                if found is None:
                    return False
                if not self.run.at_point(found[0], hub):
                    raise Stop("传送之后小地图上的位置不在无界枢纽附近，没有按铃", [found[0].frame])
        elif self.run.map.leave() is None:
            return False
        elif SCAN_ZOOMED and not first:
            pass  # the zoomed scan teleports to its own point (Scan.zoomed); no hub needed
        else:
            found = self.run.map.clean_hud("看是否在无界枢纽", STARSEA_MAP, (cr.BELL_POINT, BELL_RADIUS_PX),
                                           contact="bell")
            if found is None:
                return False
            if not self.run.at_point(found[0], hub):
                if not SCAN_ZOOMED:  # no teleport in the old scan (Codex l36-r1 finding 3)
                    raise Stop("小地图上的位置不在无界枢纽附近，这次选路不传送、不按铃", [found[0].frame])
                # the zoomed scan teleports anyway: the day's first press goes at the hub (the not-rung card's own
                # words: 「快前往流转之枢吧」; upstream rings there), so the hub first
                if self.run.map.transport(hub) is None:
                    return False
                found = self.run.map.clean_hud("看是否在无界枢纽", STARSEA_MAP, (cr.BELL_POINT, BELL_RADIUS_PX),
                                               contact="bell")
                if found is None:
                    return False
                if not self.run.at_point(found[0], hub):
                    raise Stop("传送之后小地图上的位置不在无界枢纽附近，没有按铃", [found[0].frame])
        self.choice = choice = cm.Choice(routes, remaining=None if first else SOUL_TOTAL - have,
                                         walked=tuple(cr.WALKED_ROUTES))
        self.star, self.ring_tpl = cm.templates()
        self.watch()
        if first:  # the day's first press: its cinematic hides everything (CINEMATIC_WAIT_S), so no scan after it;
            # the card read once the open world is back, then the further presses scan (upstream: the bell task
            # rings first, the crystals task's own presses come after it)
            say(self.rt, "结晶选路：按铃（今天第一次）。")
            if not self.run.ring(hub, day, extra=False):
                return False
            self.lift = self.run.bell_lift
            self.note("bell_lift", extras=0, first=True)
            if not self.cinematic() or not self.starsea_map(STARSEA_MAP):
                return False
            # measurement only: what the map shows once the open world is back (not counted: no visibility window)
            self.note("first_bell_map", frame=self.keep("first-bell-map", self.entry.frame),
                      hits=[hit.log() for hit in cm.classify(self.entry.frame, self.star, self.ring_tpl)])
            card = self.run.map.card()
            if card is None:
                return False
            have = souls(card)
            self.keep_card(card)
            self.note("card_after", card=card.kind, counters=[list(c) for c in card.counters])
            if have is None:
                raise Stop("按铃之后地图卡片仍然没有读成「已召唤摇铃」", [self.run.map.card_frame])
            if self.run.map.card_day != day:
                raise Stop("选路的途中过了每日 4 点重置，停下", [self.run.map.card_frame])
            if have >= SOUL_TOTAL:
                self.note("outcome", outcome=cm.ALREADY)
                self.outcome = (cm.ALREADY, None)
                announce(self.rt, "结晶选路：星之魄已经 3/3，今天的结晶已收集，不再按铃、不选路线。")
                return self.run.map.leave() is not None and not stopping(self.rt)
            choice.remaining = SOUL_TOTAL - have
            if self.run.map.leave() is None:
                return False
            found = self.run.map.clean_hud("看是否在无界枢纽", STARSEA_MAP, (cr.BELL_POINT, BELL_RADIUS_PX), contact="bell")
            if found is None:
                return False
            if not self.run.at_point(found[0], hub):
                raise Stop("小地图上的位置不在无界枢纽附近，这次选路不传送、不按铃", [found[0].frame])
        if SCAN_ZOOMED:
            return self.zoomed(choice, day, refusals)
        extras, view = 0, None  # view: the one the next bell's drags go toward (the first bell's: from its first frame)
        while True:
            say(self.rt, "结晶选路：在无界枢纽多按一次铃（结晶任务的附加按铃，记在这个账号今天的记录里）。")
            if not self.run.ring(hub, day, extra=True):
                return False
            extras += 1
            self.lift = self.run.bell_lift
            self.note("bell_lift", extras=extras)
            if not self.starsea_map(STARSEA_MAP) or not self.run.map.zoom():
                return False
            view = self.window(choice, view)  # a view counts as served once a drag toward it went out (window)
            if self.rt.stopped:
                return False
            # the markers have faded: the card's counters on two frames; after a drag the map behind the card may
            # add text (12-08 18:30, lead 42), so an unreadable card keeps the count read before (no press collects)
            card = self.run.map.card(unknown_ok=True)
            if card is None:
                return False
            have = souls(card)
            self.keep_card(card)
            self.note("card_after", card=card.kind, counters=[list(c) for c in card.counters])
            if card.kind == "unknown":
                cr.same_day(day, [self.run.map.card_frame])
            elif have is None:
                raise Stop("按铃之后地图卡片仍然没有读成「已召唤摇铃」", [self.run.map.card_frame])
            elif self.run.map.card_day != day:
                raise Stop("选路的途中过了每日 4 点重置，停下", [self.run.map.card_frame])
            else:
                choice.remaining = SOUL_TOTAL - have
            if len(choice.locations) > choice.remaining:
                raise Stop(f"地图上认出的结晶标记（{len(choice.locations)} 个）比卡片上还没收集的（{choice.remaining} 个）多",
                           [self.run.map.card_frame])
            kind, chosen, candidates = choice.outcome()
            nxt = cm.steer(self.opening, choice.edges_at_open, choice.served | choice.shown) \
                if self.opening is not None else None
            self.note("bell_result", view=view, outcome=kind, known=[[round(v, 1) for v in p] for p in choice.locations],
                      next_view=nxt, served=sorted(choice.served), shown=sorted(choice.shown))
            if kind in (cm.SELECTED, cm.ALREADY, cm.NOTHING) or choice.complete():
                break  # all markers known: another bell cannot change the choice
            view = nxt
            if nxt is None or extras >= cr.EXTRA_PER_RUN or self.run.record.extras(day) >= self.run.extra_per_day:
                break
            if self.run.map.leave() is None:
                return False
        self.report_choice(kind, chosen, candidates, refusals)
        if self.run.map.leave() is None:
            return False
        self.note("left")
        return kind in (cm.SELECTED, cm.PARTIAL, cm.ALREADY) and not stopping(self.rt)

    def zoomed(self, choice, day, refusals) -> bool:
        """The zoomed scan (SCAN_ZOOMED), from the open world at the hub after the card (and the day's first press):
        a teleport to crystal_markers.SCAN_POINT (Teleport.transport, the map flow's rules); the map opened there and
        set to the scan level (scan_level; the teleport leaves it at the maximum), left; at that point by the minimap
        (else Stop, nothing pressed) ONE further press (Run.ring(extra=True): the bell rule's record and limits, the
        bell's template where it belongs, the walker's frame rules); right after its lift the map (its first frame at
        the scan level, else the level set) and window's frames until VISIBLE_S, a drag only as the fallback for route
        points that view does not show while markers are missing; the card read again, the outcome reported, the map
        left (the character stays at SCAN_POINT; the task teleports to the chosen route's start from there)."""
        from android import crystal_markers as cm
        from android.teleport import STARSEA_MAP, Stop, say, stopping
        from android.move import BELL_RADIUS_PX
        cr = self.cr
        point = cr.checkpoint(cm.SCAN_POINT)
        choice.band = False
        say(self.rt, f"结晶选路：传送到「{cm.SCAN_POINT}」，地图缩到最小，在那里多按一次铃后读标记（不拖动地图）。")
        # already there (crystal_route.Run.already_at: a confident minimap fix within AT_POINT_U): no teleport, nothing
        # sent; the character's own marker covers the point's pillar on the map (12-11 16:57, risk 549)
        if self.run.already_at(point):
            self.note("already_at", point=cm.SCAN_POINT)
            say(self.rt, f"角色已经在{cm.SCAN_POINT}，没有传送。")
        elif self.run.map.transport(point) is None:
            return False
        if not self.starsea_map(STARSEA_MAP) or not self.scan_level(self.entry):
            return False
        if self.run.map.leave() is None:
            return False
        found = self.run.map.clean_hud(f"看是否在{cm.SCAN_POINT}", STARSEA_MAP, (cr.BELL_POINT, BELL_RADIUS_PX),
                                       contact="bell")
        if found is None:
            return False
        if not self.run.at_point(found[0], point):
            raise Stop(f"小地图上的位置不在{cm.SCAN_POINT}附近，没有按铃", [found[0].frame])
        say(self.rt, f"结晶选路：在{cm.SCAN_POINT}多按一次铃（结晶任务的附加按铃，记在这个账号今天的记录里）。")
        if not self.run.ring(point, day, extra=True):
            return False
        self.lift = self.run.bell_lift
        self.note("bell_lift", extras=1, at=cm.SCAN_POINT)
        if not self.starsea_map(STARSEA_MAP) or not self.scan_level(self.entry):
            return False
        self.window(choice, None)
        if self.rt.stopped:
            return False
        card = self.run.map.card(unknown_ok=True)
        if card is None:
            return False
        have = souls(card)
        self.keep_card(card)
        self.note("card_after", card=card.kind, counters=[list(c) for c in card.counters])
        if card.kind == "unknown":
            cr.same_day(day, [self.run.map.card_frame])
        elif have is None:
            raise Stop("按铃之后地图卡片仍然没有读成「已召唤摇铃」", [self.run.map.card_frame])
        elif self.run.map.card_day != day:
            raise Stop("选路的途中过了每日 4 点重置，停下", [self.run.map.card_frame])
        else:
            choice.remaining = SOUL_TOTAL - have
        if len(choice.locations) > choice.remaining:
            raise Stop(f"地图上认出的结晶标记（{len(choice.locations)} 个）比卡片上还没收集的（{choice.remaining} 个）多",
                       [self.run.map.card_frame])
        kind, chosen, candidates = choice.outcome()
        self.note("bell_result", outcome=kind, known=[[round(v, 1) for v in p] for p in choice.locations],
                  served=self.scan_served)
        self.report_choice(kind, chosen, candidates, refusals)
        if self.run.map.leave() is None:
            return False
        self.note("left")
        return kind in (cm.SELECTED, cm.PARTIAL, cm.ALREADY) and not stopping(self.rt)

    def window(self, choice, view=None):
        """The map frames of one bell until crystal_markers.VISIBLE_S after its lift (see the module docstring), the
        drags toward ``view`` (None: chosen on the first frame by crystal_markers.steer, then served); returns the
        view (None when there was none to go to). Frames are kept in memory and saved (masked) once the time is
        over."""
        from android import crystal_markers as cm
        from android import pages
        from android.teleport import DRAG_GAIN, DRAG_HOLD_MS, DRAG_MS, MAP_TITLE, MAX_ZOOM_SCALE, Pose, Stop, guard
        tp = self.run.map
        deadline = self.lift + cm.VISIBLE_S
        kept, costs = [], []
        drags, expected = 0, None
        self.opening = None
        self.scan_served = False  # SCAN_ZOOMED: a counted frame showed SCAN_CENTRE near the screen's middle
        choice.edges_at_open = []

        def count(look, ended, pose, label):
            """``look`` counted when captured before the deadline: its hits classified, its markers merged."""
            if ended > deadline:
                return None
            hits = cm.classify(look.frame, self.star, self.ring_tpl, band=choice.band)
            try:
                record = choice.add(pose, hits)
            except ValueError as error:
                raise Stop(str(error), [look.frame]) from None
            for index, centre in enumerate(cm.VIEWS):
                sx, sy = pose.to_screen(*centre)
                if abs(sx - 640) <= 120 and abs(sy - 360) <= 80:
                    choice.shown.add(index)
            if SCAN_ZOOMED:
                self.scan_served = True
            kept.append((label, look.frame))
            self.note(CHOICE_LINE, label=label, captured=round(look.at - self.lift, 3), ended=round(ended - self.lift, 3),
                      drags=drags, **record)
            return hits

        while not self.rt.stopped:
            asked = time.monotonic()
            if asked >= deadline:
                break
            look = tp.capture()
            if look is None:
                return None
            ended = time.monotonic()
            costs.append(ended - asked)
            if look.state != "map" or not pages.is_exactly(look.screen, MAP_TITLE):
                raise Stop("读取结晶标记时画面不是大地图", [look.frame])
            pose = tp.located(look.frame, "读取结晶标记", expected, scale=cm.SCAN_SCALE if SCAN_ZOOMED else MAX_ZOOM_SCALE)
            expected = pose
            hits = count(look, ended, pose, "look")
            if hits is None:
                break
            if self.opening is None:
                self.opening = pose
                choice.edges_at_open = list(choice.edges)
            if choice.complete():
                break
            if SCAN_ZOOMED:  # the fallback only: one drag toward the route points this view does not show
                target = choice.unseen_centre()
                if drags >= 1 or target is None:
                    continue
            else:
                if view is None:
                    view = cm.steer(pose, choice.edges, choice.served | choice.shown)
                    if view is None:
                        break
                if drags >= DRAGS_PER_BELL:
                    break
            cost = sorted(costs)[len(costs) // 2]
            if time.monotonic() + 3 * cost + (DRAG_MS + DRAG_HOLD_MS) / 1000 + DRAG_DELAY_S > deadline:
                self.note("no_time", left=round(deadline - time.monotonic(), 3), capture=round(cost, 3))
                break
            plan = cm.plan_drag(tp.world.residual(look.frame, pose), pose,
                                target if SCAN_ZOOMED else cm.VIEWS[view], hits)
            if plan is None:
                self.note("no_drag", view=view)
                break
            begin, end = [list(point) for point in plan]

            def drag(seen, pose=pose, begin=begin, end=end):
                if seen.state != "map" or not pages.is_exactly(seen.screen, MAP_TITLE):
                    return None
                here = tp.view_of(seen.frame, pose)
                if here is None:
                    return None
                at = time.monotonic()
                found = count(seen, at, here, "drag_frame") or cm.classify(seen.frame, self.star, self.ring_tpl,
                                                                           band=choice.band)
                residual = tp.world.residual(seen.frame, here)
                for point in (begin, end):
                    if not cm.blank(residual, point) or any(math.dist(point, hit.centre) < cm.DRAG_CLEAR for hit in found):
                        return None
                    guard(seen.recognize, [*point, 1, 1], seen.frame)
                return {"begin": begin, "end": end, "duration": DRAG_MS, "end_hold": DRAG_HOLD_MS}
            sent_at = time.monotonic()
            if not tp.send("拖动地图找结晶标记", drag, action="Swipe", delay=DRAG_DELAY_S):
                return None
            drags += 1
            if not SCAN_ZOOMED:
                choice.served.add(view)  # only a drag that went out serves its view (12-08: one with no time did not)
            moves = ((end[0] - begin[0]) * DRAG_GAIN, (end[1] - begin[1]) * DRAG_GAIN)
            expected = Pose(pose.x - moves[0] * pose.scale, pose.y - moves[1] * pose.scale, pose.score, pose.second,
                            pose.scale)
            self.note("drag", view=view, begin=begin, end=end, took=round(time.monotonic() - sent_at, 3),
                      expected=expected.log())
        for label, frame in kept:
            self.keep(f"choice-{label}", frame)
        return view

    def report_choice(self, kind, chosen, candidates, refusals):
        from android import crystal_markers as cm
        from android.teleport import announce
        choice = self.choice
        known = "、".join(f"({x:.1f}, {y:.1f})" for x, y in choice.locations) or "无"
        top = "；".join(f"{c['route']} 号 最远 {c['distance']:.1f}、平均 {c['mean_distance']:.1f}" for c in candidates[:3])
        self.outcome = (kind, None if chosen is None else chosen["route"])
        self.note("outcome", outcome=kind, chosen=None if chosen is None else chosen["route"],
                  candidates=[{**c, "marker_distances": [round(d, 2) for d in c["marker_distances"]]} for c in candidates],
                  known=[[round(v, 2) for v in p] for p in choice.locations], remaining=choice.remaining,
                  frames=choice.frames, served=sorted(choice.served), shown=sorted(choice.shown))
        words = {cm.SELECTED: "认全了标记", cm.PARTIAL: "只认出一部分标记（按上游的做法仍可选路）",
                 cm.NOTHING: "所有路线的位置都看过了，没有认出标记", cm.INCOMPLETE: "标记没有认全，选不出路线",
                 cm.ALREADY: "星之魄已经 3/3"}
        line = f"结晶选路：{words[kind]}；还没收集的 {choice.remaining} 个，认出 {len(choice.locations)} 个：{known}。"
        walked = tuple(choice.walked)
        on_walked = cm.on_walked(choice.locations, choice.routes, walked) if choice.locations else 0
        if chosen is not None:
            why = refusals.get(chosen["route"])
            line += f"选中 {chosen['route']} 号路线（{top}）。"
            line += f"这条路线现在走路会拒绝：{why}" if why else "这条路线的漂浮段都在走路的范围内。"
            if walked and chosen["route"] not in walked:
                line += (f"认出的 {len(choice.locations)} 个标记里有 {on_walked} 个在现在会走的路线"
                         f"（{'、'.join(map(str, walked))} 号）上。")
        elif candidates:
            line += f"最近的几条：{top}。"
        announce(self.rt, line)
        if choice.locations:
            self.record_markers(kind, None if chosen is None else chosen["route"], walked, on_walked)

    def record_markers(self, kind, chosen, walked, on_walked):
        """One line per scan that read markers, per game account (the orchestrator 12-10 09:5x: evidence on how the
        day's places rotate): DATA_ROOT/config/android/accounts/<key>/crystal_markers.jsonl with the game day, the
        markers' map positions, the chosen route and whether the task walks it. Nothing is sent; a write that fails is
        logged and the run goes on."""
        binding = getattr(self.run, "binding", None)
        key = getattr(binding, "key", None)
        if key is None:
            return
        from account_state import game_day
        from android.account import record_path
        from android.crystal_route import now_utc
        from android.paths import DATA_ROOT
        now = now_utc()
        line = {"time": now.isoformat(timespec="seconds"), "day": str(game_day(now)), "outcome": kind,
                "markers": [[round(x, 1), round(y, 1)] for x, y in self.choice.locations],
                "remaining": self.choice.remaining, "chosen": chosen,
                "walked": chosen is not None and chosen in walked, "on_walked": on_walked}
        try:
            path = record_path(DATA_ROOT, key, MARKER_RECORD)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(line, ensure_ascii=False) + "\n")
        except (OSError, ValueError) as error:
            self.rt.log(f"结晶标记记录没有写进去：{error}", detail=True)


def run(rt, mode) -> bool:
    """scan=card, bell, choose or zoom (see the module docstring); errors end as in crystal_route.run."""
    from android import actions, pages
    from android import crystal_route as cr
    from android.paths import android_output_dir
    from android.teleport import Stop, say
    from navigation.models import NavigationError
    if mode not in MODES:
        rt.log("结晶标记测量：参数 scan 只能是 card、bell、choose、zoom、view 或 leave，没有执行。")
        return False
    try:
        scan = Scan(rt, android_output_dir("android_scan", datetime.now().strftime("%Y%m%d-%H%M%S")))
        scan.note("start", mode=mode)
        if mode == "choose":
            say(rt, "结晶选路（开发用，不走路线）：在无界枢纽按铃后打开地图认结晶标记、选路线，报告选到的路线和距离，然后返回大世界。")
            return bool(scan.choose()) and not rt.stopped
        if mode == "leave":
            say(rt, "关闭地图（开发用）：画面是地图页面时点左上角的返回箭头回到大世界，别的画面什么都不点。")
            return bool(scan.leave_map()) and not rt.stopped
        if mode == "view":
            say(rt, "读结晶标记的视图（开发用，不按铃）：打开星海地图缩到最小、往路线中间拖一次，关图再打开看视图是否保留，"
                    "然后放回最大、返回大世界。")
            return bool(scan.view_check()) and not rt.stopped
        if mode == "zoom":
            say(rt, "地图缩放测量（开发用，不按铃）：打开星海地图，放到最大再缩小两次，每一档截图；关图再打开看是否保留缩放，"
                    "然后放回最大、返回大世界。")
            return bool(scan.zoom_levels()) and not rt.stopped
        if mode == "card":
            say(rt, "结晶标记测量（只看卡片）：打开星海地图读卡片上的计数，然后返回；不按铃、不传送。")
            return bool(scan.card_only()) and not rt.stopped
        return bool(scan.bell()) and not rt.stopped
    except Stop as error:
        for index, frame in enumerate(error.frames):
            rt.diagnostic(f"android_scan_stop_{index}", str(error), image=frame)
        cr.fail(rt, str(error))
    except pages.FrameMismatch as error:
        rt.diagnostic("android_scan_stop_0", pages.diagnostic_reason(error), image=error.frame)
        cr.fail(rt, str(error))
    except (pages.GuardRefusal, actions.ScreenUnrecognised, NavigationError, cr.RecordError) as error:
        frame = getattr(error, "frame", None)
        if frame is not None:
            rt.diagnostic("android_scan_stop_0", pages.diagnostic_reason(error), image=frame)
        cr.fail(rt, str(error))
    return False
