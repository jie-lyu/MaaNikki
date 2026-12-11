"""Dev-only: one teleport to a named 星海 point and a look at the arrival, nothing else (walking track, P7; the
orchestrator's 2026-12-05 decision). Reached only through the runner-only crystal-route entry with
``--option look=<point>`` (android.crystal_route.run hands over before anything of the route runs), so the same
switch and gates hold (android.dev_actions).

What it does: Teleport.transport to the point (the minimap tap and every map input under the map flow's rules; the
arrival judged by Teleport.hud_verdict on 星海, which also confirms the run's same-run linkage of a far quest bar,
move.confirm_link), then LOOK_FRAMES fresh frames, each saved with both UID areas masked
(android.session.masked_frame) and classified (move.classify, the walker's first-frame rule on 星海 with the linkage,
the minimap fix around the point), one JSON line per frame in DATA_ROOT/logs/android/teleport_look/<time>/look.jsonl.
Before anything is sent, the game account is told from the HUD (identify_account), so the far quest bar the run reads
on its starting map is written to that account's record (android.far_bar) once the map opened from there shows its
region. The first frame of the point's panel is kept too (panel.png, masked). No bell, no walking, no second teleport,
no tap on the arrival screen. An arrival the walker would refuse (a bar of an
unexpected shape included) stops with its frame saved, which is what a capture-only look wants. The character is left
at the point it arrived at, the game running. Already there (one fresh frame: the open world and a trusted minimap fix
within LOOK_THERE_U of the point, the product's Run.already_at check): the map is not opened and nothing is
sent, since the character's own arrow covers the point's icon on the map (12-11 22:51); the frames are taken there.
"""
from __future__ import annotations

from datetime import datetime
import json
import time

LOOK_FRAMES = 3
LOOK_INTERVAL_S = 1.0
# Already there for the dev look: within the dev walk's mid-route start radius (crystal_walk.MID_START_RADIUS, 3 u), so
# that a walk=N:… after the look always starts (12-11 23:25: with the product's AT_POINT_U, 15 u, the look left the
# character 14 u from 无界枢纽 and walk=2:49 refused its 9 u start radius). Farther, the teleport as before.
LOOK_THERE_U = 3.0


def run(rt, name) -> bool:
    """True when the teleport arrived and the frames were saved and classified."""
    from android import actions, pages
    from android.crystal_route import checkpoint
    from android.teleport import STARSEA_MAP, Stop, Teleport, say
    from navigation.models import NavigationError
    if not isinstance(name, str) or not name:
        rt.log("只看传送：参数 look 必须是星海传送点的名字，没有执行。")
        return False
    try:
        point = checkpoint(name)
        say(rt, f"只看传送：传送到「{name}」，到了之后只截图、不点任何东西，角色会留在那里。")
        if not identify_account(rt):
            return False
        tp = LookTeleport(rt)
        if _already_there(tp, point):
            # the character's own arrow covers the point's icon on the map (crystal_route.Run.already_at): the map is
            # not opened, nothing is sent; the look's frames are taken where it stands
            say(rt, f"只看传送：角色已经在「{name}」（小地图定位在 {LOOK_THERE_U:.0f} 内），没有打开地图、没有点任何东西，"
                    "已经在那里。")
        elif tp.transport(point) is None:
            return False
        return _look(rt, tp, name, (float(point["x"]), float(point["y"])), STARSEA_MAP)
    except Stop as error:
        for index, frame in enumerate(error.frames):
            rt.diagnostic(f"android_look_stop_{index}", str(error), image=frame)
        _fail(rt, str(error))
    except pages.FrameMismatch as error:
        rt.diagnostic("android_look_stop_0", pages.diagnostic_reason(error), image=error.frame)
        _fail(rt, str(error))
    except (pages.GuardRefusal, actions.ScreenUnrecognised, NavigationError) as error:
        frame = getattr(error, "frame", None)
        if frame is not None:
            rt.diagnostic("android_look_stop_0", pages.diagnostic_reason(error), image=frame)
        _fail(rt, str(error))
    return False


def _already_there(tp, point) -> bool:
    """One fresh frame (nothing sent) shows the open world and a confident minimap fix within LOOK_THERE_U of ``point``
    (crystal_route.at_point, the product's Run.already_at check with the dev walk's bound)."""
    from android.crystal_route import at_point
    look = tp.capture()
    return look is not None and look.state == "hud" and at_point(tp.reader, look.frame, point, LOOK_THERE_U)


def _fail(rt, reason) -> bool:
    """crystal_route.fail with, when this run kept a far bar but did not write it before stopping (no teleport sent
    yet), the plain note that nothing was recorded and a re-run from the same place is safe (far_bar.unwritten_note)."""
    from android.crystal_route import fail
    from android.far_bar import unwritten_note
    note = unwritten_note(rt)
    return fail(rt, f"{reason}；{note}" if note else reason)


def _look_folder():
    from android.paths import android_output_dir
    folder = android_output_dir("teleport_look", datetime.now().strftime("%Y%m%d-%H%M%S"))
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _teleport_class():
    from android.teleport import Teleport

    class Looking(Teleport):
        """Teleport that also keeps, UID-masked, the first frame showing the point's panel (the map around the point
        above it: for the 星忆晶树 marker east of 无界枢纽, walking unit 2). Nothing else differs; no input added."""

        folder = None
        located_count = 0

        def located(self, frame, what, expected=None):
            """As Teleport.located; every frame it judges is kept too, UID-masked, with the whole-map match and the
            prediction (for fitting the 3.0 map; no input added)."""
            from android.session import masked_frame
            from diagnostics import save_image
            self.folder = self.folder or _look_folder()
            index, self.located_count = self.located_count, self.located_count + 1
            save_image(self.folder / f"map-{index:02d}.png", masked_frame(frame))
            pose = self.world.locate(frame)
            with (self.folder / "map.jsonl").open("a", encoding="utf-8") as handle:
                handle.write(json.dumps({"index": index, "what": what, "pose": pose.log(), "trusted": pose.trusted,
                                         "expected": expected.log() if expected is not None else None},
                                        ensure_ascii=False) + "\n")
            return super().located(frame, what, expected)

        def select(self, name, x, y, pose):
            look = super().select(name, x, y, pose)
            if look is not None:
                from android.session import masked_frame
                from diagnostics import save_image
                self.folder = self.folder or _look_folder()
                save_image(self.folder / "panel.png", masked_frame(look.frame))
            return look
    return Looking


def LookTeleport(rt):
    return _teleport_class()(rt)


def identify_account(rt) -> bool:
    """The game account from the HUD (android.account.identify, nothing sent), so the run's far quest bar is recorded
    for it (android.far_bar). An account that cannot be told stops the run before anything is sent (Stop); False when
    the run stopped."""
    from android import account, far_bar
    from android.teleport import Stop
    try:
        binding = account.identify(rt)
    except account.Unidentified as error:
        raise Stop(f"{account.refusal(error)}，不知道是哪个账号的任务栏记录，没有开始", error.frames) from None
    if binding is None:
        return False
    far_bar.set_account(rt, binding.key)
    return True


def _look(rt, tp, name, point, map_id) -> bool:
    from android import move
    from android.session import masked_frame
    from android.teleport import observation
    from diagnostics import save_image
    folder = getattr(tp, "folder", None) or _look_folder()
    for index in range(LOOK_FRAMES):
        if rt.stopped:
            return False
        look = tp.capture()
        if look is None:
            return False
        verdict = move.classify(look.screen, look.recognize, look.frame) if look.screen.kind == "hud" else None
        record = {"time": datetime.now().astimezone().isoformat(timespec="milliseconds"), "point": name,
                  "screen": look.screen.kind, "state": look.state,
                  "frame": save_image(folder / f"{index:02d}-look.png", masked_frame(look.frame)).name}
        if verdict is not None:
            obs = move.bar_ledger(rt, move.bar_glyph(rt, observation(look, verdict)))
            rule = move.first_frame_rule(obs, tp.reader, map_id, linked=move.linked_bar(rt, map_id))
            fix = tp.reader.fix(look.frame, point, 40.0)
            record.update(kind=obs.kind, reason=obs.reason, tracker=list(obs.regions), name_only=obs.name_only,
                          quest_distance=obs.quest_distance, first_frame_rule=list(rule[:2]), old=obs.shadow,
                          glyph=obs.glyph,
                          linked=move.linked_bar(rt, map_id) is not None, fix=fix.log())
        with (folder / "look.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
        if index + 1 < LOOK_FRAMES and not rt.pause(LOOK_INTERVAL_S):
            return False
    rt.log(f"只看传送：已到「{name}」，存了 {LOOK_FRAMES} 张图（UID 已遮），没有点任何东西。")
    return not rt.stopped
