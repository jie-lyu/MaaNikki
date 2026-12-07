"""Dev-only: the crystals task's first looks on the phone (walking track, lead 36; orchestrator 2026-12-07 14:3x,
sessions (a) and (b) of the route-choice plan). Reached only through the runner-only crystal-route entry with
``--option scan=card|bell`` (android.crystal_route.run hands over before anything of the route runs), so the same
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
"""
from __future__ import annotations

from datetime import datetime
import json
import time

SCAN_S = 20.0
SCAN_INTERVAL_S = 0.6
MODES = ("card", "bell")
SOUL_TOTAL = 3  # 星之魄's n/3 on the rung card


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

    def starsea_map(self, map_id):
        """The map opened by its minimap tap; its first frame must be the map page itself with the 星海 card (read
        only, nothing selected); else stop with that frame (left by the back arrow first when it is the map page).
        False when the run stopped."""
        from android.teleport import STARSEA, Stop, region_card
        entry = self.run.map.open_map(map_id)
        if entry is None:
            return False
        self.note("map_entry", state=entry.state, frame=self.keep("entry", entry.frame))
        if entry.state == "map" and region_card(entry.recognize) == STARSEA:
            return True
        if entry.state == "map":
            self.run.map.leave(map_unknown_ok=True)
        raise Stop("打开的地图不是显示星海卡片的地图页面，这次测量不切换地区，没有点别的", [entry.frame])

    def refuse_on_map(self):
        """A start on the map page (a scan stopped mid-way leaves it open): stop with what to do, nothing tapped."""
        from android.teleport import Stop
        look = self.run.map.capture()
        if look is not None and look.state in ("map", "menu", "panel"):
            raise Stop("开始时画面是地图页面（可能是上一次测量中途停下留下的）：请先点地图左上角的返回箭头回到大世界，"
                       "再开始；这次什么都没有点", [look.frame])

    def read_card(self, map_id=None):
        if not self.starsea_map(map_id):
            return None
        card = self.run.map.card()
        if card is None:
            return None
        self.note("card", card=card.kind, counters=[list(c) for c in card.counters], day=str(self.run.map.card_day),
                  frame=self.keep("card", self.run.map.card_frame))
        return card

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


def run(rt, mode) -> bool:
    """scan=card or scan=bell (see the module docstring); errors end as in crystal_route.run."""
    from android import actions, pages
    from android import crystal_route as cr
    from android.paths import android_output_dir
    from android.teleport import Stop, say
    from navigation.models import NavigationError
    if mode not in MODES:
        rt.log("结晶标记测量：参数 scan 只能是 card 或 bell，没有执行。")
        return False
    try:
        scan = Scan(rt, android_output_dir("android_scan", datetime.now().strftime("%Y%m%d-%H%M%S")))
        scan.note("start", mode=mode)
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
