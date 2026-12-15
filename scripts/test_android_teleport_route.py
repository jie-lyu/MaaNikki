"""Android big-map teleport and the 星海 crystal route entry offline (agent/android/teleport.py, crystal_route.py): the 星海
crystal route on the scripted map (crystal_route.run, its stops and rungs) and the look after a teleport.
python/python.exe -B scripts/test_android_teleport_route.py

Runs on any OS without an emulator. The map localisation, the blank-terrain check and the drag planning run on a crop of
a real max-zoom map frame (scripts/fixtures/android/map_terrain_max.jpg, from .build/android/map-survey 05b); the flows
run against scripted screens reacting to the taps and swipes the real flow sends; the nodes and OCR run through the
real MaaFramework (both resource layers) on frames composed from UID-free crops of the survey frames.
scripts/android/teleport_frames.py repeats the recognition and decisions on the full saved frames (local only).

Split by test class from test_android_teleport.py (refactor lead 122); the map instance, the account
stand-ins, the route's clock and the setUpModule these files share are in
android_test_support/teleport_fixtures.py.
"""
from __future__ import annotations

import contextlib
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("MAAFW_BINARY_PATH", str(ROOT / "maafw"))  # Windows CI's maa package has no bin of its own
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))

import numpy as np  # noqa: E402
from android import account, crystal_route, move, teleport, teleport_look  # noqa: E402
from android.actions import Screen  # noqa: E402
from android.teleport import Card, Stop  # noqa: E402
from android_test_support.teleport import FakeWorld, HUB, HudIo, MAIN, READER  # noqa: E402
from android_test_support.teleport_fixtures import (  # noqa: E402,F401  (setUpModule: the module fixture)
    setUpModule, ACCOUNT, Accounts, DAY, SAFE_NOON)


# ---- the route entry ----

MAP_LOOK = SimpleNamespace(state="map", recognize="星海", frame="map frame")  # the map's first frame (region_card stubbed)


class FakeMap:
    """Teleport stand-in for the route's runs: map opens, cards, teleports and leaves recorded in ``calls``.
    ``leave``: what every leave gives (True, False or an exception), or a list of them, one per leave (then True);
    ``states``: what each capture shows (then the open world); ``failing``: points whose teleport gives None."""

    def __init__(self, cards, *, leave=True, states=(), failing=()):
        self.cards, self.calls, self.card_frame = list(cards), [], "card frame"
        self._leave = list(leave) if isinstance(leave, list) else None
        self._leave_all = leave
        self.states, self.captured, self.failing = list(states), [], set(failing)
        self.card_day = None
        self.io = SimpleNamespace(observe=lambda: None)  # crystal_scan.Scan.watch wraps it (never called here)

    def open_map(self, map_id=None):
        self.calls.append(f"open {map_id}" if map_id else "open")
        return MAP_LOOK

    def region(self, name="星海", entry=None):
        self.calls.append("region")
        assert entry is MAP_LOOK  # the first map frame is carried in
        return True

    def card(self, *, unknown_ok=False):
        from account_state import game_day
        self.calls.append("card")
        card = self.cards.pop(0)
        if isinstance(card, Exception):
            raise card
        self.card_day = game_day(crystal_route.now_utc())  # the captures' own time (Teleport.card)
        return card

    def capture(self):
        state = self.states.pop(0) if self.states else "hud"
        self.captured.append(state)
        return SimpleNamespace(state=state, frame=f"{state} frame")

    def clean_hud(self, what, map_id, disc, **kwargs):
        self.calls.append("clean_hud")
        return SimpleNamespace(frame="hud frame"), None

    def transport(self, record):
        self.calls.append(f"transport {record['name']}")
        if record["name"] in self.failing:
            return None
        return float(record["x"]), float(record["y"])

    def await_hud(self, what, seconds, destination=None):
        self.calls.append("await")
        return "hud look"

    def leave(self, map_id=teleport.STARSEA_MAP, *, map_unknown_ok=False):
        self.calls.append("leave unknown_ok" if map_unknown_ok else "leave")
        outcome = (self._leave.pop(0) if self._leave else True) if self._leave is not None else self._leave_all
        if isinstance(outcome, Exception):
            raise outcome
        return "hud look" if outcome else None


SOULS3 = Card("rung", 30, ((3, 3), (30, 30), (100, 100)))  # 星之魄 3/3: the day's crystals collected


def route_run(cards, *, chosen=3, outcome="arrived", transient=None, ring=True, record=None, leave=True,
              user_stop=False, stop_after_walk=False, clock=None, identify=None, options=None, states=(),
              away=True, failing=(), refusal=None, walk_ends_at_hub=False):
    """crystal_route.run (the product flow, Run.run; ``options``: the dev options) with the map, the bells, the walk
    and the scan's marker part faked. The route choice is the real crystal_scan.Scan.choose(product=True) up to its
    zoomed scan: the card, the day's first press at the hub (``away``: the minimap fix puts the character elsewhere
    until a teleport to the hub) and its record and day rules. Scan.zoomed is a stand-in: the teleport to the scan
    point, one further press there, the map opened, the card read and kept, the outcome ("selected", ``chosen``) or,
    for None, ("nothing", None), the map left. ``refusal``: the walker's float plan refusing the chosen route;
    ``user_stop``: True, or a function of the map calls so far, for the published stop; ``walk_ends_at_hub``: the
    minimap fix after the walk puts the character at the hub.
    Returns (result, rt, map calls, rings) with rings [(point name, extra)]; rt.walks [(route, hint, len(calls) when
    the walk began)], rt.chooses (Scan.choose calls), rt.run (the Run) and rt.captured (the capture states)."""
    from android import crystal_markers, crystal_scan, route_resume
    Run, Scan = crystal_route.Run, crystal_scan.Scan
    rt = SimpleNamespace(stopped=False, logs=[], _frame_still_valid=Mock(return_value=True),
                         pause=Mock(return_value=True), diagnostic=Mock(), TOUCH_KEY_ATTEMPTS=3)
    rt.log = lambda text, detail=False: rt.logs.append(text)
    record = record or crystal_route.BellRecord(tempfile.mkdtemp(), ACCOUNT)
    run = Run(rt, reader=READER, world=FakeWorld(), io=HudIo(), record=record, accounts=Accounts(identify=identify))
    run.map = FakeMap(cards, leave=leave, states=states, failing=failing)
    calls = run.map.calls
    rings, rt.walks, rt.chooses, rt.run, rt.captured = [], [], [], run, run.map.captured
    times = list(clock) if clock is not None else [SAFE_NOON]
    original_choose = Scan.choose

    def fake_ring(self, point, day, *, extra=False):
        rings.append((point["name"], extra))
        if not extra:
            record.mark(day, "pressed")
        self.bell_lift = 0.0
        return ring

    def fake_at_point(self, obs, point):
        # at a point: after a teleport there with no walk or other teleport since; at the hub also (``away`` False)
        # from the start until the first walk or teleport elsewhere
        moves = [(i, c) for i, c in enumerate(calls) if c.startswith("transport ")]
        moves += [(w[2] - 0.5, f"transport {crystal_route.HUB}" if walk_ends_at_hub else "walk") for w in rt.walks]
        if not moves:
            return point["name"] == crystal_route.HUB and not away
        return max(moves)[1] == f"transport {point['name']}"

    def fake_zoomed(scan, choice, day, refusals):
        point = crystal_route.checkpoint(crystal_markers.SCAN_POINT)
        if scan.run.map.transport(point) is None or not scan.run.ring(point, day, extra=True):
            return False
        if not scan.starsea_map(teleport.STARSEA_MAP):
            return False
        card = scan.run.map.card(unknown_ok=True)
        scan.keep_card(card)
        scan.outcome = (crystal_markers.SELECTED, chosen) if chosen is not None else (crystal_markers.NOTHING, None)
        return scan.run.map.leave() is not None and chosen is not None

    def spied_choose(scan, product=False):
        rt.chooses.append(product)
        return original_choose(scan, product=product)

    def fake_walk(self, route, hint):
        rt.walks.append((route, hint, len(calls)))
        result = SimpleNamespace(outcome=outcome, ok=outcome == "arrived", transient=transient,
                                 message="已到达目标位置。", attempted=3, confirmed=3)
        return route_resume.RouteWalk(result)

    def published():
        if callable(user_stop):
            return user_stop(calls)
        return user_stop or (stop_after_walk and bool(rt.walks))
    with patch.object(Run, "ring", fake_ring), patch.object(Run, "walk", fake_walk), \
            patch.object(Run, "at_point", fake_at_point), patch.object(Scan, "zoomed", fake_zoomed), \
            patch.object(Scan, "choose", spied_choose), patch.object(Scan, "cinematic", lambda self: True), \
            patch.object(Scan, "keep", lambda self, name, frame: f"{name}.png"), \
            patch.object(crystal_markers, "templates", lambda resource=None: (None, None)), \
            patch.object(crystal_markers, "classify", lambda *a, **k: []), \
            patch("android.teleport.region_card", lambda recognize: recognize), \
            patch("android.paths.android_output_dir", side_effect=lambda *parts: Path(tempfile.mkdtemp())), \
            patch("android.device.android_user_stop", side_effect=lambda *a, **k: published()), \
            patch.object(crystal_route, "now_utc", side_effect=lambda: times.pop(0) if len(times) > 1 else times[0]), \
            patch.object(crystal_route, "Run", side_effect=lambda rt_: run), reports(rt), \
            (patch("android.move.float_plan", return_value=refusal) if refusal else contextlib.nullcontext()):
        result = crystal_route.run(rt, {"kind": "android_crystal_route", **(options or {})})
    return result, rt, calls, rings


def reports(rt, during_write=None):
    """teleport.announce's file write and display stubbed: shown texts go to rt.logs (as say's do);
    ``during_write()`` runs inside the write (a stop published then)."""
    stack = contextlib.ExitStack()
    stack.enter_context(patch("android.registration.write_message",
                              side_effect=lambda text, display, report=None: during_write and during_write()))
    stack.enter_context(patch.object(teleport, "show", side_effect=lambda rt_, text: rt_.logs.append(text)))
    return stack


RUNG4 = Card("rung", 4, ((3, 0), (30, 4), (100, 0)))


RUNG9 = Card("rung", 9, ((3, 1), (30, 9), (100, 3)))


class TeleportLookTests(unittest.TestCase):
    """The dev-only teleport-and-look (crystal-route entry with look=<point>): one teleport, frames saved and judged,
    nothing else (no bell, no walk, no second teleport, no tap after the arrival)."""

    def run_look(self, options, *, transport=None, frames=3, identified=None, fix=(1300.0, 997.4, True), state="hud"):
        from android.minimap import Fix
        if identified is None:
            identified = SimpleNamespace(key=account.account_key("123456789"))
        rt = SimpleNamespace(stopped=False, logs=[], diagnostic=Mock(), pause=Mock(return_value=True))
        rt.log = lambda text, detail=False: rt.logs.append(text)
        bar = ("前往银岸沙滩了解大喵的神秘计划",)
        look = teleport.Look(0.0, Screen("hud", {"duck": [30, 18, 54, 54]}), np.zeros((720, 1280, 3), np.uint8),
                             lambda *a: None, state)
        reader = SimpleNamespace(map_id="starsea", present=lambda f: True,
                                 fix=lambda *a: Fix(fix[0], fix[1], 0.8, 0.0, 1.0, fix[2]))
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"MAANIKKI_DATA_DIR": folder}), \
                patch.object(teleport.Teleport, "transport", side_effect=transport or (lambda self, cp: (1, 2)),
                             autospec=True) as moved, \
                patch.object(teleport.Teleport, "capture", return_value=look) as captured, \
                patch("android.minimap.MinimapReader", return_value=reader), \
                patch("android.move.classify", return_value=move.Verdict("hud", "", bar, (), True)), \
                patch.object(crystal_route.Run, "ring") as ring, patch.object(crystal_route.Run, "walk") as walk, \
                patch.object(account, "identify", **({"side_effect": identified} if callable(identified)
                                                     else {"return_value": identified})) as told, reports(rt):
            result = crystal_route.run(rt, {"kind": "android_crystal_route", **options})
            records = [json.loads(line) for path in Path(folder).rglob("look.jsonl")
                       for line in path.read_text(encoding="utf-8").splitlines()]
            images = sorted(path.name for path in Path(folder).rglob("*-look.png"))
        ring.assert_not_called()
        walk.assert_not_called()
        self.told = told
        return result, rt, moved, captured, records, images

    def test_one_teleport_then_frames_saved_and_judged(self):
        result, rt, moved, captured, records, images = self.run_look({"look": "星梦群屿·主岛"})
        self.assertTrue(result, rt.logs)
        self.assertEqual(moved.call_count, 1)
        self.assertEqual(moved.call_args.args[1]["name"], "星梦群屿·主岛")
        self.assertEqual(captured.call_count, teleport_look.LOOK_FRAMES + 1)  # the already-there check's frame first
        self.assertEqual(images, ["00-look.png", "01-look.png", "02-look.png"])
        self.assertEqual([r["tracker"] for r in records], [["前往银岸沙滩了解大喵的神秘计划"]] * 3)
        self.assertTrue(all("first_frame_rule" in r and "fix" in r for r in records))

    def test_already_there_opens_no_map_and_sends_nothing_then_looks(self):
        # 12-11 22:51: look=无界枢纽 with the character at the hub opened the map and refused the icon its own arrow
        # covered; with a trusted fix within LOOK_THERE_U of the point nothing is sent and the frames are still taken
        result, rt, moved, captured, records, images = self.run_look({"look": "星梦群屿·主岛"}, fix=(1435.5, 998.5, True))
        self.assertTrue(result, rt.logs)
        self.assertEqual(moved.call_count, 0)
        self.assertEqual(captured.call_count, teleport_look.LOOK_FRAMES + 1)
        self.assertEqual(len(records), teleport_look.LOOK_FRAMES)
        self.assertTrue(any("已经在那里" in text for text in rt.logs), rt.logs)

    def test_not_already_there_teleports_as_before(self):
        # one mutation per condition of the check: the fix untrusted, beyond LOOK_THERE_U, the frame not the HUD
        for kwargs in ({"fix": (1433.7, 997.4, False)}, {"fix": (1433.7 + teleport_look.LOOK_THERE_U + 0.3, 997.4, True)},
                       {"fix": (1433.7, 997.4, True), "state": "map"}):
            with self.subTest(**kwargs):
                result, rt, moved, captured, records, images = self.run_look({"look": "星梦群屿·主岛"}, **kwargs)
                self.assertEqual(moved.call_count, 1)
                self.assertFalse(any("已经在那里" in text for text in rt.logs), rt.logs)

    def test_the_account_is_told_before_the_teleport_and_an_unknown_one_stops_before_any_tap(self):
        # the far-bar record is per account (android.far_bar): the look run identifies first, nothing sent
        result, rt, moved, captured, records, images = self.run_look({"look": "无界枢纽"})
        self.assertTrue(result, rt.logs)
        self.told.assert_called_once()
        self.assertEqual(rt.android_account_key, account.account_key("123456789"))

        def unknown(rt_):
            raise account.Unidentified("左下角没有读到 UID", [np.zeros((720, 1280, 3), np.uint8)])
        result, rt, moved, captured, records, images = self.run_look({"look": "无界枢纽"}, identified=unknown)
        self.assertFalse(result)
        self.assertEqual((moved.call_count, captured.call_count), (0, 0))

    def test_the_point_panels_first_frame_is_kept_masked_and_nothing_else_changes(self):
        frame = np.full((720, 1280, 3), 200, np.uint8)
        panel = teleport.Look(0.0, None, frame, None, "panel")
        rt = SimpleNamespace(stopped=False)
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"MAANIKKI_DATA_DIR": folder}), \
                patch.object(teleport.Teleport, "select", return_value=panel) as base:
            tp = teleport_look.LookTeleport(rt)
            self.assertIs(tp.select("无界枢纽", 1.0, 2.0, "pose"), panel)
            base.assert_called_once_with("无界枢纽", 1.0, 2.0, "pose")
            saved = list(Path(folder).rglob("panel.png"))
            self.assertEqual(len(saved), 1)
            import cv2
            image = cv2.imread(str(saved[0]))
            self.assertEqual(int(image[700, 50].max()), 0)  # the HUD's UID corner masked
            self.assertEqual(int(image[310, 1000].max()), 0)  # the menu profile panel's UID place masked
        with patch.object(teleport.Teleport, "select", return_value=None):
            self.assertIsNone(teleport_look.LookTeleport(rt).select("无界枢纽", 1.0, 2.0, "pose"))

    def test_a_refused_arrival_stops_with_its_frame_saved_and_an_unknown_point_does_nothing(self):
        frame = np.zeros((720, 1280, 3), np.uint8)

        def refused(self, cp):
            raise Stop("传送之后大世界上任务栏的位置有多余的文字", [frame])
        result, rt, moved, captured, records, images = self.run_look({"look": "星梦群屿·主岛"}, transport=refused)
        self.assertFalse(result)
        rt.diagnostic.assert_called_once()
        self.assertEqual((captured.call_count, records, images), (1, [], []))  # only the already-there check's frame
        result, rt, moved, captured, records, images = self.run_look({"look": "不存在的点"})
        self.assertFalse(result)
        self.assertEqual((moved.call_count, captured.call_count), (0, 0))


class RouteTests(unittest.TestCase):
    """The crystals task (Run.run): the account, the route choice (crystal_scan.Scan.choose(product=True): the card,
    the day's first press, the zoomed scan), routes 2 and 3 walked, the card after, the hub."""

    def test_the_account_is_told_before_anything(self):
        # Account review round 1, finding 1: an unreadable or disagreeing UID stops the run before the map opens,
        # whatever the card would say: no capture, no transport, no press, no record, no scan.
        for reason in ("左下角没有读到 UID", "两张截图上读到的 UID 不一样"):
            def unidentified(rt_, reason=reason):
                raise account.Unidentified(reason, ["hud frame"])
            for cards in ([Card("not_rung")], [RUNG4, RUNG9], [SOULS3]):
                with self.subTest(reason=reason, card=cards[0].kind):
                    record = crystal_route.BellRecord(tempfile.mkdtemp(), ACCOUNT)
                    result, rt, calls, rings = route_run(cards, identify=unidentified, record=record)
                    self.assertFalse(result)
                    self.assertEqual((calls, rings, rt.captured, rt.chooses, rt.walks), ([], [], [], [], []))
                    self.assertIn(f"认不出现在登录的是哪个游戏账号（{reason}），不知道是哪个账号的按铃记录，没有开始",
                                  rt.logs[-1])
                    self.assertEqual(rt.diagnostic.call_args.kwargs["image"], "hud frame")
                    self.assertFalse(record.path.exists())
        result, rt, calls, rings = route_run([Card("not_rung")], identify=lambda rt_: None)  # stopped: nothing more
        self.assertEqual((result, calls, rings, rt.captured, rt.chooses), (False, [], [], [], []))
        # the dev route too
        result, rt, calls, rings = route_run([RUNG4], identify=lambda rt_: None, options={"route": "3"})
        self.assertEqual((result, calls, rt.captured), (False, [], []))

    def test_not_rung_first_press_at_the_hub_then_the_scan_and_route_3(self):
        result, rt, calls, rings = route_run([Card("not_rung"), RUNG4, RUNG4, RUNG9])
        self.assertTrue(result, rt.logs)
        self.assertEqual(rt.chooses, [True])  # the product's choice: its day limit, the account not told again
        self.assertEqual(rings, [("无界枢纽", False), (MAIN["name"], True)])
        self.assertEqual(calls, ["open", "card", "leave", "clean_hud", "transport 无界枢纽", "clean_hud",
                                 "open starsea", "card", "leave", "clean_hud",
                                 "transport 星梦群屿·主岛", "open starsea", "card", "leave",
                                 "open starsea", "region", "card", "leave", "transport 无界枢纽"])
        self.assertIn("星光结晶：路线前 4/30，路线后 9/30（本趟 +5）。星之魄 1/3。", rt.logs)
        self.assertIn("已传送回无界枢纽。", rt.logs)
        self.assertEqual(rt.run.extra_per_day, crystal_route.EXTRA_PER_DAY)

    def test_chosen_route_3_walks_from_the_scan_point_without_a_teleport(self):
        from navigation.models import load_route
        result, rt, calls, rings = route_run([RUNG4, RUNG4, RUNG9], chosen=3)
        self.assertTrue(result, rt.logs)
        self.assertEqual(rings, [(MAIN["name"], True)])  # rung: no first press, no hub before the scan
        (route, hint, at), = rt.walks
        self.assertEqual(route.id, "xinghai_crystal_3")
        expected = move.route_goals(load_route(ROOT / "resource", "xinghai_crystal_3"))
        self.assertEqual(move.route_goals(route), expected)
        self.assertEqual(hint, (MAIN["x"], MAIN["y"]))  # the scan point's x,y: the scan left the character there
        self.assertEqual(calls.count("transport 星梦群屿·主岛"), 1)  # the scan's own, none for the route's start
        self.assertEqual(calls[:at], ["open", "card", "leave", "transport 星梦群屿·主岛", "open starsea", "card",
                                      "leave"])
        self.assertEqual(calls[at:], ["open starsea", "region", "card", "leave", "transport 无界枢纽"])  # card, hub

    def test_chosen_route_2_teleports_to_its_start_first(self):
        result, rt, calls, rings = route_run([RUNG4, RUNG4, RUNG9], chosen=2)
        self.assertTrue(result, rt.logs)
        (route, hint, at), = rt.walks
        self.assertEqual(route.id, "xinghai_crystal_2")
        self.assertEqual(hint, (HUB["x"], HUB["y"]))
        self.assertEqual(calls[at - 1], "transport 无界枢纽")  # the route's start, right before the walk
        self.assertEqual(calls[at:], ["open starsea", "region", "card", "leave", "transport 无界枢纽"])

    def test_a_route_not_walked_is_announced_and_the_character_sent_to_the_hub(self):
        for chosen in (5, 1, 8):
            with self.subTest(chosen=chosen):
                result, rt, calls, rings = route_run([RUNG4, RUNG4], chosen=chosen)
                self.assertFalse(result)
                self.assertEqual(rt.walks, [])
                self.assertEqual(calls[-1], "transport 无界枢纽")
                self.assertEqual([c for c in calls if c.startswith("transport")],
                                 ["transport 星梦群屿·主岛", "transport 无界枢纽"])  # the scan's, then the hub
                self.assertTrue(any(f"选到的是 {chosen} 号路线" in line and "没有走" in line for line in rt.logs),
                                rt.logs)

    def test_no_route_chosen_walks_nothing(self):
        result, rt, calls, rings = route_run([RUNG4, RUNG4], chosen=None)
        self.assertFalse(result)
        self.assertEqual(rt.walks, [])
        self.assertNotIn("transport 无界枢纽", calls)

    def test_three_souls_is_already_collected_nothing_pressed_nothing_walked(self):
        result, rt, calls, rings = route_run([SOULS3])
        self.assertTrue(result, rt.logs)
        self.assertEqual(calls, ["open", "card", "leave"])  # no teleport
        self.assertEqual((rings, rt.walks), ([], []))
        self.assertIn("今天的星光结晶已经收完（星之魄 3/3），没有摇铃，也没有走路线。", rt.logs)
        # 3/3 once the day's first press rang: no further press, no walk, no teleport after it
        result, rt, calls, rings = route_run([Card("not_rung"), SOULS3])
        self.assertTrue(result, rt.logs)
        self.assertEqual((rings, rt.walks), ([("无界枢纽", False)], []))
        self.assertEqual(calls[-3:], ["open starsea", "card", "leave"])

    def test_an_attempt_recorded_today_is_never_pressed_again(self):
        # Review round 1, finding 2: a second run (restart) the same game day with the card still not rung.
        record = crystal_route.BellRecord(tempfile.mkdtemp(), ACCOUNT)
        _result, _rt, _calls, rings = route_run([Card("not_rung"), Card("not_rung")], record=record)
        self.assertEqual(rings, [("无界枢纽", False)])
        result, rt, calls, rings = route_run([Card("not_rung")], record=record)
        self.assertFalse(result)
        self.assertEqual((rings, rt.walks), ([], []))
        self.assertEqual(calls, ["open", "card"])
        self.assertIn(crystal_route.MANUAL, rt.logs[-1])
        self.assertEqual(rt.diagnostic.call_args.kwargs["image"], "card frame")

    def test_another_accounts_attempt_does_not_block_this_one(self):
        root = tempfile.mkdtemp()
        crystal_route.BellRecord(root, "fedcba9876543210").mark(DAY, "pressed")
        record = crystal_route.BellRecord(root, ACCOUNT)
        _result, _rt, _calls, rings = route_run([Card("not_rung"), RUNG4, RUNG4, RUNG9], record=record)
        self.assertEqual(rings[0], ("无界枢纽", False))

    def test_an_unreadable_card_stops_before_any_teleport_or_bell(self):
        result, rt, calls, rings = route_run([Stop("读不出地图卡片", ["frame"])])
        self.assertFalse(result)
        self.assertEqual((rings, rt.walks), ([], []))
        self.assertEqual(calls, ["open", "card"])
        rt.diagnostic.assert_called_once()

    def test_still_not_rung_after_the_bell_stops_without_a_second_press(self):
        result, rt, calls, rings = route_run([Card("not_rung"), Card("not_rung")])
        self.assertFalse(result)
        self.assertEqual(rings, [("无界枢纽", False)])
        self.assertNotIn("transport 星梦群屿·主岛", calls)
        self.assertEqual(rt.walks, [])
        self.assertEqual(rt.diagnostic.call_args.kwargs["image"], "card frame")

    def test_a_stop_in_the_choice_closes_the_map_only_when_it_shows_and_never_after_a_user_stop(self):
        stop = Stop("读不出地图卡片", ["frame"])
        # the start's capture (the open world), then the map page after the stop: left by its back arrow
        result, rt, calls, rings = route_run([stop], states=("hud", "map"))
        self.assertFalse(result)
        self.assertEqual((calls, rt.captured), (["open", "card", "leave unknown_ok"], ["hud", "map"]))
        for state in ("hud", "menu", "panel", "other"):  # any other screen: looked at, nothing tapped
            with self.subTest(state=state):
                result, rt, calls, rings = route_run([Stop("读不出地图卡片", ["frame"])], states=("hud", state))
                self.assertEqual((calls, rt.captured), (["open", "card"], ["hud", state]))
        # a user stop published when the card was read: nothing captured or tapped after it
        result, rt, calls, rings = route_run([Stop("读不出地图卡片", ["frame"])], states=("hud", "map"),
                                             user_stop=lambda calls_: "card" in calls_)
        self.assertFalse(result)
        self.assertEqual((calls, rt.captured), (["open", "card"], ["hud"]))
        # no route chosen (the scan left the map itself): looked at once more, nothing tapped on the open world
        result, rt, calls, rings = route_run([RUNG4, RUNG4], chosen=None)
        self.assertEqual(rt.captured, ["hud", "hud"])
        self.assertNotIn("leave unknown_ok", calls)

    def test_close_map_taps_the_back_arrow_only_on_the_map_page(self):
        rt = SimpleNamespace(stopped=False, logs=[])
        rt.log = lambda text, detail=False: rt.logs.append(text)
        for state, stopped, expected in (("map", False, ["leave unknown_ok"]), ("hud", False, []),
                                         ("menu", False, []), ("map", True, [])):
            with self.subTest(state=state, stopped=stopped):
                run = crystal_route.Run(rt, reader=READER, world=FakeWorld(), io=HudIo())
                run.map = FakeMap([], states=[state])
                with patch("android.device.android_user_stop", return_value=stopped):
                    run.close_map()
                self.assertEqual(run.map.calls, expected)
                self.assertEqual(run.map.captured, [] if stopped else [state])  # a user stop: not even a capture
        run = crystal_route.Run(rt, reader=READER, world=FakeWorld(), io=HudIo())
        run.map = FakeMap([], states=["map"], leave=Stop("返回箭头没有点到", ["exit"]))
        with patch("android.device.android_user_stop", return_value=False):
            run.close_map()  # the stop being reported stays the one that counts
        self.assertIn("停下以后关地图没有成功：返回箭头没有点到", rt.logs[-1])

    def test_a_route_the_walker_refuses_is_not_teleported_to_or_walked(self):
        # (The old «refused before the account» order cannot hold: the route is known only after the scan.)
        for chosen, options in ((3, None), (2, None), (2, {"route": "2"})):
            with self.subTest(chosen=chosen, options=options):
                result, rt, calls, rings = route_run([RUNG4, RUNG4, RUNG9], chosen=chosen, options=options,
                                                     refusal="第 12 个点的漂浮跳太长")
                self.assertFalse(result)
                self.assertEqual(rt.walks, [])
                self.assertEqual(calls[-1], "leave")  # the choice's last step: no teleport to the start or the hub
                self.assertIn("第 12 个点的漂浮跳太长", rt.logs[-1])

    def test_after_a_walk_that_stopped_on_another_screen_nothing_more_is_sent(self):
        result, rt, calls, _rings = route_run([RUNG4, RUNG4], outcome="screen")
        self.assertFalse(result)
        self.assertEqual(rt.walks[0][2], len(calls))  # nothing after the walk
        self.assertIn("没有读到路线前后的星光结晶数量，收集情况没有看到。", rt.logs)

    def test_after_a_transient_stop_not_resumed_the_card_is_read_and_the_character_sent_to_the_hub(self):
        result, rt, calls, _rings = route_run([RUNG4, RUNG4, RUNG9], outcome="screen", transient="pickup")
        self.assertFalse(result)  # the walk did not arrive
        at = rt.walks[0][2]
        self.assertEqual(calls[at:], ["open starsea", "region", "card", "leave", "transport 无界枢纽"])
        self.assertIn("星光结晶：路线前 4/30，路线后 9/30（本趟 +5）。星之魄 1/3。", rt.logs)

    def test_success_needs_the_count_the_final_hud_the_hub_and_no_stop(self):
        # Review round 1, finding 9 (the leaves: the scan's after the card, its own after the markers, the route's).
        result, rt, _calls, _rings = route_run([RUNG4, RUNG4, Stop("读不出", ["final"])])
        self.assertFalse(result)
        self.assertEqual(rt.diagnostic.call_args.kwargs["image"], "final")
        result, rt, _calls, _rings = route_run([RUNG4, RUNG4, Card("unknown")])
        self.assertFalse(result)
        self.assertEqual(rt.diagnostic.call_args.kwargs["image"], "card frame")
        result, _rt, calls, _rings = route_run([RUNG4, RUNG4, RUNG9], leave=[True, True, False])
        self.assertFalse(result)
        self.assertNotIn("transport 无界枢纽", calls)
        result, rt, _calls, _rings = route_run([RUNG4, RUNG4, RUNG9], leave=[True, True, Stop("没有回到大世界", ["exit"])])
        self.assertFalse(result)
        self.assertEqual(rt.diagnostic.call_args.kwargs["image"], "exit")
        result, _rt, _calls, _rings = route_run([RUNG4, RUNG4, RUNG9], user_stop=True)
        self.assertFalse(result)
        result, rt, calls, _rings = route_run([RUNG4, RUNG4, RUNG9], outcome="blocked")
        self.assertFalse(result)  # counts read, but the walk did not arrive
        self.assertEqual(calls[-1], "transport 无界枢纽")
        result, rt, calls, _rings = route_run([RUNG4, RUNG4, RUNG9], failing=("无界枢纽",))
        self.assertFalse(result)  # the hub not reached
        self.assertNotIn("已传送回无界枢纽。", rt.logs)

    def test_a_stop_published_during_the_walk_reports_nothing(self):
        # Review round 2, finding 11: published while the walk ran (rt.stopped still False): no result reported.
        result, rt, calls, _rings = route_run([RUNG4, RUNG4, RUNG9], stop_after_walk=True)
        self.assertFalse(result)
        self.assertFalse(any("路线前" in line or "收集情况" in line for line in rt.logs), rt.logs)
        self.assertEqual(rt.walks[0][2], len(calls))

    def test_the_walk_result_is_not_logged_after_a_stop_published_during_its_write(self):
        rt = SimpleNamespace(stopped=False, logs=[])
        rt.log = lambda text, detail=False: rt.logs.append(text)
        published = []

        class Io:
            def __init__(self, rt_, folder):
                pass

            def record(self, kind, record, frame):
                if kind == "result":
                    published.append(True)  # the stop lands while the result is being written
        walker = Mock()
        walker.return_value.walk.return_value = SimpleNamespace(outcome="arrived", ok=True, message="已到达目标位置。",
                                                                position=(1, 2), attempted=3, confirmed=3,
                                                                floated=(), transient=None)
        run = crystal_route.Run(rt, reader=READER, world=FakeWorld(), io=HudIo())
        route = SimpleNamespace(id="xinghai_crystal_3", map_id="starsea", start_radius=9, timeout=900, points=())
        with patch("android.walk_diagnostics.DiagnosticIo", Io), patch("android.move.Walker", walker), \
                patch("android.move.route_goals", return_value=[]), reports(rt), \
                patch("android.device.android_user_stop", side_effect=lambda *a, **k: bool(published)):
            run.walk(route, (1, 2))
        self.assertEqual(rt.logs, [])
        self.assertEqual(walker.call_args.kwargs["map_id"], "starsea")  # the name-only rule knows the map (finding 6)

    def test_the_walk_goes_through_the_bounded_resume_with_the_route_s_goals(self):
        from android import route_resume
        rt = SimpleNamespace(stopped=False, logs=[])
        rt.log = lambda text, detail=False: rt.logs.append(text)
        records = []

        class Io:
            def __init__(self, rt_, folder):
                pass

            def record(self, kind, record, frame):
                records.append((kind, record))
        result = SimpleNamespace(outcome="arrived", ok=True, message="已到达目标位置。", position=(1, 2), attempted=3,
                                 confirmed=3, transient=None)
        walked = route_resume.RouteWalk(result, [{"reason": "拾取提示", "point": 7}])
        run = crystal_route.Run(rt, reader=READER, world=FakeWorld(), io=HudIo())
        route = crystal_route.load_crystal_route(2)
        with patch("android.walk_diagnostics.DiagnosticIo", Io), \
                patch("android.route_resume.walk", return_value=walked) as walk, reports(rt), \
                patch("android.device.android_user_stop", return_value=False):
            self.assertIs(run.walk(route, (HUB["x"], HUB["y"])), walked)
        args, kwargs = walk.call_args
        self.assertEqual(args[2], move.route_goals(route))
        self.assertEqual((args[3], args[4]), ((HUB["x"], HUB["y"]), route.timeout))
        self.assertEqual((kwargs["start_radius"], kwargs["map_id"]), (route.start_radius, "starsea"))
        self.assertEqual(records[-1][1]["resumes"], walked.resumes)
        self.assertTrue(rt.logs[-1].startswith("2 号路线：已到达目标位置。"), rt.logs)
        self.assertIn("途中自动接着走了 1 次：拾取提示（第 7 个点）。", rt.logs[-1])

    def test_a_stop_published_during_the_message_write_displays_nothing(self):
        # Route review round 3, finding 10: the stop lands inside the message file write of 「本趟 +5」 (and of the
        # walk's arrival): nothing is displayed. Without a stop it is written (no display text, marked as a report)
        # and then displayed.
        published = []
        rt = SimpleNamespace(stopped=False, logs=[])
        rt.log = lambda text, detail=False: rt.logs.append(text)
        run = crystal_route.Run(rt, reader=READER, world=FakeWorld(), io=HudIo())
        with reports(rt, during_write=lambda: published.append(True)), \
                patch("android.device.android_user_stop", side_effect=lambda *a, **k: bool(published)):
            run.report(4, 9)
        self.assertEqual(rt.logs, [])
        with reports(rt), patch("android.device.android_user_stop", return_value=False), \
                patch("android.registration.write_message") as write:
            self.assertTrue(teleport.announce(rt, "星光结晶：路线前 4/30，路线后 9/30（本趟 +5）。"))
        write.assert_called_once_with("星光结晶：路线前 4/30，路线后 9/30（本趟 +5）。", None,
                                      report="星光结晶：路线前 4/30，路线后 9/30（本趟 +5）。")
        self.assertEqual(rt.logs, ["星光结晶：路线前 4/30，路线后 9/30（本趟 +5）。"])

    def test_the_card_and_the_press_belong_to_one_day(self):
        import datetime as dt
        near_reset = dt.datetime(2026, 11, 26, 20, 5, tzinfo=dt.timezone.utc)  # 04:05 UTC+8
        result, rt, calls, rings = route_run([Card("not_rung")], clock=[near_reset])
        self.assertFalse(result)
        self.assertEqual((rings, calls), ([], ["open", "card"]))
        self.assertIn("太近", rt.logs[-1])
        next_day = dt.datetime(2026, 11, 26, 21, 0, tzinfo=dt.timezone.utc)  # the card read before 04:00, then 05:00
        result, rt, calls, rings = route_run([Card("not_rung"), RUNG4], clock=[SAFE_NOON, SAFE_NOON, next_day])
        self.assertFalse(result)
        self.assertEqual(rings, [("无界枢纽", False)])
        self.assertIn("过了每日 4 点重置", rt.logs[-1])
        self.assertEqual(rt.walks, [])

    def test_dev_route_3_skips_the_bell_and_the_scan(self):
        result, rt, calls, rings = route_run([RUNG4, RUNG9], options={"route": "3"})
        self.assertTrue(result, rt.logs)
        self.assertEqual((rings, rt.chooses), ([], []))  # no bell, no Scan.choose (so no markers)
        self.assertNotIn("clean_hud", calls)
        (route, hint, at), = rt.walks
        self.assertEqual((route.id, hint), ("xinghai_crystal_3", (MAIN["x"], MAIN["y"])))
        # the card read for the count, the map left, the route's start (a teleport: the scan did not put it there)
        self.assertEqual(calls[:at], ["open", "card", "leave", "transport 星梦群屿·主岛"])
        self.assertEqual(calls[at:], ["open starsea", "region", "card", "leave", "transport 无界枢纽"])
        # the start on the map page is refused (Scan.refuse_on_map); the route's start and the hub each looked at
        # first for a character already there (Run.already_at)
        self.assertEqual(rt.captured, ["hud", "hud", "hud"])
        self.assertIn("星光结晶：路线前 4/30，路线后 9/30（本趟 +5）。星之魄 1/3。", rt.logs)

    def test_dev_route_2_starts_at_the_hub(self):
        result, rt, calls, rings = route_run([RUNG4, RUNG9], options={"route": " 2 "})
        self.assertTrue(result, rt.logs)
        self.assertEqual((rings, rt.chooses), ([], []))
        (route, hint, at), = rt.walks
        self.assertEqual((route.id, hint), ("xinghai_crystal_2", (HUB["x"], HUB["y"])))
        self.assertEqual(calls[:at], ["open", "card", "leave", "transport 无界枢纽"])

    def test_an_unconfirmed_end_is_decided_by_the_card(self):
        # the orchestrator 12-10 08:4x: the walk's end not confirmed is no stop; the card read after it decides
        from android import move
        result, rt, calls, rings = route_run([RUNG4, SOULS3], options={"route": "3"}, outcome=move.END_UNCONFIRMED)
        self.assertTrue(result, rt.logs)
        self.assertIn("终点位置未确认：卡片上星之魄 3/3，算作完成。", rt.logs)
        self.assertEqual(calls[-1], "transport 无界枢纽")
        self.assertEqual(len(rt.walks), 1)
        result, rt, calls, rings = route_run([RUNG4, RUNG9], options={"route": "3"}, outcome=move.END_UNCONFIRMED)
        self.assertFalse(result)
        self.assertIn("终点位置未确认：按上面卡片的数量报告，没有重走。", rt.logs)
        self.assertIn("星光结晶：路线前 4/30，路线后 9/30（本趟 +5）。星之魄 1/3。", rt.logs)
        self.assertEqual((len(rt.walks), calls[-1]), (1, "transport 无界枢纽"))
        result, rt, calls, rings = route_run([RUNG4, SOULS3], options={"route": "3"}, outcome="lost")
        self.assertFalse(result)  # any other stop stays what it is, whatever the card says
        self.assertFalse(any("终点位置未确认" in line for line in rt.logs))

    def test_at_point_needs_a_trusted_fix_without_a_ridge_reading_near_the_point(self):
        rt = SimpleNamespace(stopped=False, logs=[], log=lambda text, detail=False: None)
        cases = ((True, dict(reliable=True, ridge=None, x=HUB["x"] + 10, y=HUB["y"] - 10), True),
                 (False, dict(reliable=True, ridge=None, x=HUB["x"], y=HUB["y"]), False),  # no minimap
                 (True, dict(reliable=False, ridge=None, x=HUB["x"], y=HUB["y"]), False),
                 (True, dict(reliable=True, ridge=(1.0, 2.0), x=HUB["x"], y=HUB["y"]), False),
                 (True, dict(reliable=True, ridge=None, x=HUB["x"] + crystal_route.AT_POINT_U + 1, y=HUB["y"]), False))
        for present, fix, expected in cases:
            with self.subTest(present=present, fix=fix):
                reader = SimpleNamespace(present=lambda frame, p=present: p,
                                         fix=lambda frame, point, radius, f=fix: SimpleNamespace(**f))
                run = crystal_route.Run(rt, reader=reader, world=FakeWorld(), io=HudIo(),
                                        record=crystal_route.BellRecord(tempfile.mkdtemp(), ACCOUNT),
                                        accounts=Accounts())
                self.assertIs(run.at_point(SimpleNamespace(frame="hud frame"), HUB), expected)

    def test_a_character_already_at_a_teleports_point_is_not_teleported(self):
        # 12-10 07:41: standing at the hub, the character's arrow covered the hub's pillar icon on the map and the
        # teleport stopped on "icon not as expected" (the orchestrator 12-10 07:5x: skip it when a fix puts it there)
        result, rt, calls, rings = route_run([RUNG4, RUNG9], options={"route": "2"}, away=False)
        self.assertTrue(result, rt.logs)
        (route, hint, at), = rt.walks
        self.assertEqual((route.id, hint), ("xinghai_crystal_2", (HUB["x"], HUB["y"])))
        self.assertEqual(calls[:at], ["open", "card", "leave"])  # no teleport to the route's start
        self.assertIn("角色已经在无界枢纽，没有传送。", rt.logs)
        self.assertEqual(calls[at:][-1], "transport 无界枢纽")  # the walk ended elsewhere: back by teleport
        self.assertIn("已传送回无界枢纽。", rt.logs)
        result, rt, calls, rings = route_run([RUNG4, RUNG9], options={"route": "3"}, walk_ends_at_hub=True)
        self.assertTrue(result, rt.logs)
        (route, hint, at), = rt.walks
        self.assertEqual(calls[at:], ["open starsea", "region", "card", "leave"])  # no teleport back
        self.assertIn("角色已经在无界枢纽，没有再传送。", rt.logs)
        self.assertNotIn("已传送回无界枢纽。", rt.logs)
        for states in (["hud", "map"], ["hud", "transition"]):  # the open world must show for the skip
            with self.subTest(states=states):
                result, rt, calls, rings = route_run([RUNG4, RUNG9], options={"route": "2"}, away=False, states=states)
                (route, hint, at), = rt.walks
                self.assertEqual(calls[:at], ["open", "card", "leave", "transport 无界枢纽"])

    def test_dev_route_on_the_map_page_or_with_an_unreadable_card_does_nothing_more(self):
        for options in ({"route": "3"}, None):  # the product's choice refuses the same way
            with self.subTest(options=options):
                result, rt, calls, rings = route_run([RUNG4], options=options, states=("map", "map"))
                self.assertFalse(result)
                # refused at the start, before close_map can apply: no card, no bell, no walk, nothing tapped (as
                # the refusal's text says)
                self.assertEqual((calls, rings, rt.walks), ([], [], []))
                self.assertIn("开始时画面是地图页面", rt.logs[-1])
        result, rt, calls, rings = route_run([Stop("读不出地图卡片", ["frame"])], options={"route": "3"})
        self.assertFalse(result)
        self.assertEqual((calls, rt.walks), (["open", "card"], []))

    def test_wrong_options_are_refused_before_anything(self):
        # (The old «off Android nothing runs» half is structural now: this package runs only in the Android agent,
        # and nikki.android.crystal_route needs the runner's switch first, EntryTests.)
        for options in ({"route": 6}, {"route": "4"}, {"route": "x"}, {"route": ""}, {"route": "7"},
                        {"route": "3", "scan": "card"}, {"route": "3", "walk": "3:5"}, {"x": "1"}):
            with self.subTest(options=options):
                rt = SimpleNamespace(stopped=False, logs=[])
                rt.log = lambda text, detail=False, rt=rt: rt.logs.append(text)
                with patch.object(crystal_route, "Run") as run, patch("android.crystal_scan.run") as scan, \
                        patch("android.crystal_walk.run") as walk:
                    self.assertFalse(crystal_route.run(rt, {"kind": "android_crystal_route", **options}))
                run.assert_not_called()
                scan.assert_not_called()
                walk.assert_not_called()
                self.assertEqual(len(rt.logs), 1)  # the refusal only: no notice either
                self.assertNotIn(crystal_route.NOTICE, rt.logs)
        rt = SimpleNamespace(stopped=False, logs=[])
        rt.log = lambda text, detail=False: rt.logs.append(text)
        with patch.object(crystal_route, "Run") as run:
            crystal_route.run(rt, {"kind": "android_crystal_route", "route": "x"})
        self.assertEqual(rt.logs, ["route 只能是 1、2、3、5，没有执行。"])

    def test_the_notices_come_first_in_order(self):
        for words in ("预览", "星之魄已经 3/3", "无界枢纽", "星梦群屿·主岛", "只走 2 号和 3 号路线", "不走",
                      "同一个游戏日最多 3 次", "传送回无界枢纽"):
            self.assertIn(words, crystal_route.NOTICE)
        self.assertNotIn("固定走 3 号路线", crystal_route.NOTICE)
        self.assertIn(str(crystal_route.EXTRA_PER_DAY), crystal_route.NOTICE)
        for words in ("每次运行最多接着走 5 次", "另算，每次运行最多 8 次", "什么都不点", "UID", "遮住", "logs/android/on_error/", "不要用「导出日志」"):
            self.assertIn(words, crystal_route.STOP_NOTE)
        for words in ("阻止再按一次", "手动打开星海地图", "手动摇一次铃", "不会有任何损失"):
            self.assertIn(words, crystal_route.BELL_NOTE)
        self.assertEqual(crystal_route.WALKED_ROUTES, (2, 3))
        _result, rt, _calls, _rings = route_run([RUNG4, RUNG4, RUNG9])
        self.assertEqual(rt.logs[:3], [crystal_route.NOTICE, crystal_route.STOP_NOTE, crystal_route.BELL_NOTE])
        _result, rt, _calls, _rings = route_run([RUNG4, RUNG9], options={"route": "3"})
        self.assertEqual(rt.logs[:3], [crystal_route.NOTICE, crystal_route.STOP_NOTE, crystal_route.BELL_NOTE])

    def test_the_crystal_count_and_the_route_loader(self):
        self.assertEqual(crystal_route.crystal_count(RUNG9), 9)
        for card in (None, Card("not_rung"), Card("unknown"), Card("rung", 0, ((3, 1),))):
            self.assertIsNone(crystal_route.crystal_count(card))
        self.assertEqual(crystal_route.ROUTE.format(number=3), "xinghai_crystal_3")
        for number in crystal_route.WALKED_ROUTES:
            route = crystal_route.load_crystal_route(number)  # the walker's float plan accepts the walked routes
            self.assertEqual((route.id, route.map_id), (f"xinghai_crystal_{number}", "starsea"))
        from navigation.models import NavigationError
        with patch("android.move.float_plan", return_value="漂浮跳太长"), self.assertRaises(NavigationError):
            crystal_route.load_crystal_route(3)
        with self.assertRaises(NavigationError):
            crystal_route.load_crystal_route(99)


if __name__ == "__main__":
    unittest.main()
