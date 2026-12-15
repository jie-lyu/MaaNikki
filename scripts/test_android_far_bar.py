"""The per-account far quest bar record (agent/android/far_bar.py; the third deliberate narrowing of move review
round 1 item 1, orchestrator 2026-12-05): written when a run keeps a far bar and knows its map and account, used
through the run's own teleport (confirmed by a minimap fix) and for the map-opening tap with the map not known."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import os
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))
os.environ.setdefault("MAAFW_BINARY_PATH", str(ROOT / "maafw"))  # Windows CI: no maa/bin (an imported test set it)

from android import account, far_bar, move, teleport  # noqa: E402
from android.minimap import Fix  # noqa: E402
from android.move import Observation  # noqa: E402
from android.teleport import Stop  # noqa: E402

from android_test_support import hud  # noqa: E402
from android_test_support import walk as sim  # noqa: E402
from android_test_support import teleport as tt  # noqa: E402  (the scripted teleport game)


def setUpModule():
    hud.pixel_free_frames()


BAR = "前往银岸沙滩了解大喵的神秘计划"
KEY = account.account_key("123456789")
HUB_POINT = (834.327, 1019.073)
NOW = datetime(2026, 12, 6, 1, 0, tzinfo=timezone.utc)


class Frame:
    def __init__(self, index):
        self.index = index


def runtime(**fields):
    rt = SimpleNamespace(stopped=False, logs=[])
    rt.log = lambda text, detail=False: rt.logs.append(text)
    rt.android_bar_glyph = object()  # the start burst's glyph reference: inert on frames without pixels
    for name, value in fields.items():
        setattr(rt, name, value)
    return rt


def far_obs(metres=8944, name=BAR):
    return Observation(Frame(1), "hud", 0.0, regions=(name, move.TRACKER_DISTANCE), quest_distance=metres)


def name_only(name=BAR, *, evidence=True, kind="hud"):
    return Observation(Frame(1), kind, 0.0, regions=(name,), name_only=evidence)


class DataDir(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        for target, value in (("android.paths.DATA_ROOT", Path(self.folder.name)), ("android.paths.RESOURCE_ROOT", ROOT)):
            patcher = patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def path(self, key=KEY):
        return account.record_path(Path(self.folder.name), key, far_bar.RECORD_NAME)

    def stored(self):
        path = self.path()
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None

    def write(self, *, name=BAR, metres=8944, map_id="miraland", at=NOW, key=KEY, **extra):
        path = self.path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        data = {"schema_version": 1, "scope": "android_game_account", "account": key, "name": name, "metres": metres,
                "map": map_id, "at": at.isoformat(timespec="seconds"), **extra}
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


class WriteTests(DataDir):
    def test_written_when_a_kept_far_bar_meets_a_known_map_and_the_account_in_either_order(self):
        # the look run: the bar is kept on the HUD first, the map comes from the card read after the minimap tap
        rt = runtime(android_account_key=KEY)
        move.bar_ledger(rt, far_obs())
        self.assertIsNone(self.stored())
        far_bar.note_map(rt, "miraland")
        data = self.stored()
        self.assertEqual((data["name"], data["metres"], data["map"], data["account"]), (BAR, 8944, "miraland", KEY))
        self.assertIsNotNone(datetime.fromisoformat(data["at"]).tzinfo)
        # a walk: the map from its first trusted fix, then the bar
        self.path().unlink()
        rt = runtime(android_account_key=KEY)
        far_bar.note_map(rt, "miraland")
        self.assertIsNone(self.stored())
        move.bar_ledger(rt, far_obs(8940))
        self.assertEqual(self.stored()["metres"], 8940)

    def test_nothing_is_written_without_the_account_or_the_map_or_a_far_bar(self):
        rt = runtime()
        move.bar_ledger(rt, far_obs())
        far_bar.note_map(rt, "miraland")
        self.assertIsNone(self.stored())  # no account identified
        rt = runtime(android_account_key=KEY)
        move.bar_ledger(rt, far_obs())
        self.assertIsNone(self.stored())  # map not known
        rt = runtime(android_account_key=KEY)
        far_bar.note_map(rt, "miraland")
        move.bar_ledger(rt, far_obs(150))  # under QUEST_MIN_DISTANCE_M: not kept
        move.bar_ledger(runtime(android_account_key=KEY), far_obs(name="登上鸣鸣列车"))  # no danger word: not kept
        self.assertIsNone(self.stored())

    def test_a_bar_read_before_the_runs_teleport_is_never_written_for_the_map_known_after_it(self):
        rt = runtime(android_account_key=KEY)
        move.bar_ledger(rt, far_obs())  # kept on 奇迹大陆, map not known yet
        move.note_teleport(rt, "starsea", HUB_POINT, "微风绿野", "星海")  # 传送 went out
        far_bar.note_map(rt, "starsea")  # the walker's fix on 星海 after the arrival
        self.assertIsNone(self.stored())
        # and a map known before the teleport is not paired with a bar kept after it
        rt = runtime(android_account_key=KEY)
        far_bar.note_map(rt, "miraland")
        move.note_teleport(rt, "starsea", HUB_POINT, "微风绿野", "星海")
        move.bar_ledger(rt, far_obs())
        self.assertIsNone(self.stored())

    def test_refreshed_on_a_changed_reading_and_after_the_refresh_interval(self):
        rt = runtime(android_account_key=KEY)
        far_bar.note_map(rt, "miraland")
        move.bar_ledger(rt, far_obs(8944))
        first = self.stored()["at"]
        self.assertFalse(far_bar.refresh(rt))  # the same reading just written
        rt.android_quest_bar = (BAR, 8943)
        self.assertTrue(far_bar.refresh(rt))  # a changed reading
        later = datetime.now(timezone.utc) + timedelta(seconds=far_bar.REFRESH_S + 1)
        self.assertTrue(far_bar.refresh(rt, later))
        self.assertNotEqual(self.stored()["at"], first)

    def test_the_walkers_trusted_first_fix_tells_the_map(self):
        walk, io = sim.walker(sim.World((0, 0), yaw=0.0), map_id="miraland")
        io.rt = runtime(android_account_key=KEY, android_quest_bar=(BAR, 8944), android_bar_place=0)
        walk.reader.map_id = "miraland"
        walk.walk([move.Goal(0, -6)], (0, 0), 60)
        self.assertEqual(self.stored()["map"], "miraland")

    def test_the_region_card_names_the_map(self):
        self.assertEqual(far_bar.region_map("微风绿野"), "miraland")
        self.assertEqual(far_bar.region_map("纪念山地"), "miraland")  # survey region, not in checkpoints.json
        self.assertEqual(far_bar.region_map("星海"), "starsea")
        for region in ("西西亚城", "银岸沙滩", "蒙克莱坡地"):  # 3.0's 西西亚 (upstream's list)
            self.assertEqual(far_bar.region_map(region), "cicia")
        for unknown in (None, "", "心愿原野", "不存在的地区"):
            self.assertIsNone(far_bar.region_map(unknown))


class ReadTests(DataDir):
    def test_a_valid_record_is_read_for_its_account_within_seven_days(self):
        self.write()
        rt = runtime(android_account_key=KEY)
        self.assertEqual(far_bar.recorded(rt, NOW), (BAR, 8944, "miraland"))
        self.assertEqual(far_bar.recorded(rt, NOW + timedelta(days=7)), (BAR, 8944, "miraland"))  # no game-day limit
        self.assertIsNone(far_bar.recorded(rt, NOW + timedelta(days=7, seconds=1)))  # expired
        self.assertIsNone(far_bar.recorded(rt, NOW - timedelta(seconds=far_bar.FUTURE_SLACK_S + 1)))  # future-dated
        self.assertIsNotNone(far_bar.recorded(rt, NOW - timedelta(seconds=far_bar.FUTURE_SLACK_S)))
        self.assertIsNone(far_bar.recorded(runtime(), NOW))  # no account identified
        self.assertIsNone(far_bar.recorded(runtime(android_account_key=account.account_key("987654321")), NOW))

    def test_a_record_for_3_0s_西西亚_is_read_and_written_from_its_card(self):
        # 2026-12-05 22:09: the card 「西西亚城」 (upstream's cicia map, no tiles bundled)
        rt = runtime(android_account_key=KEY)
        move.bar_ledger(rt, far_obs(1018, "寻找唱诗蓝龙"))
        far_bar.note_map(rt, far_bar.region_map("西西亚城"))
        self.assertEqual(self.stored()["map"], "cicia")
        self.assertEqual(far_bar.recorded(rt), ("寻找唱诗蓝龙", 1018, "cicia"))
        self.assertEqual(far_bar.unknown_map_bar(rt), ("寻找唱诗蓝龙", 1018))

    def test_anything_odd_in_the_file_reads_as_no_record(self):
        rt = runtime(android_account_key=KEY)
        cases = {
            "another account inside": dict(key=KEY, account_override=True),
            "near": dict(metres=150),
            "metres as text": dict(metres="8944"),
            "unknown map": dict(map_id="atlantis"),
            "empty name": dict(name=""),
            "naive time": dict(at=NOW.replace(tzinfo=None)),
            "schema": dict(schema_version=2),
        }
        for label, fields in cases.items():
            with self.subTest(label):
                override = fields.pop("account_override", False)
                self.write(**fields)
                if override:
                    data = json.loads(self.path().read_text(encoding="utf-8"))
                    data["account"] = account.account_key("987654321")
                    self.path().write_text(json.dumps(data), encoding="utf-8")
                self.assertIsNone(far_bar.recorded(rt, NOW))
        self.path().write_text("{broken", encoding="utf-8")
        self.assertIsNone(far_bar.recorded(rt, NOW))

    def test_the_unknown_map_tap_never_uses_a_record_of_starsea(self):
        rt = runtime(android_account_key=KEY)
        self.write(at=datetime.now(timezone.utc))
        self.assertEqual(far_bar.unknown_map_bar(rt), (BAR, 8944))
        self.write(map_id="starsea", at=datetime.now(timezone.utc))
        self.assertIsNone(far_bar.unknown_map_bar(rt))


class UseTests(DataDir):
    class Reader:
        map_id = "starsea"

        def __init__(self, fix):
            self.result = fix

        def present(self, frame):
            return True

        def fix(self, frame, hint, search):
            return self.result

    def arrived(self, rt, fix=None):
        move.note_teleport(rt, "starsea", HUB_POINT, "星海", "星海")
        good = Fix(HUB_POINT[0] + 2, HUB_POINT[1] - 1, 0.8, 30.0, 1.0, True)
        move.confirm_link(rt, "starsea", object(), self.Reader(fix or good))
        return move.linked_bar(rt, "starsea")

    def test_a_run_starting_on_starsea_links_through_its_own_confirmed_teleport(self):
        self.write(at=datetime.now(timezone.utc))
        self.assertEqual(self.arrived(runtime(android_account_key=KEY)), (BAR, 8944))
        # the arrival must be confirmed by a trusted fix near the point
        for fix in (Fix(HUB_POINT[0] + 12, HUB_POINT[1], 0.8, 30.0, 1.0, True),
                    Fix(HUB_POINT[0], HUB_POINT[1], 0.3, 30.0, 1.0, False)):
            self.assertIsNone(self.arrived(runtime(android_account_key=KEY), fix))
        self.assertIsNone(self.arrived(runtime()))  # no account: no record
        self.write(map_id="starsea", at=datetime.now(timezone.utc))
        self.assertIsNone(self.arrived(runtime(android_account_key=KEY)))  # the record's own map
        # a run that kept a far bar itself goes by the same-run rule only (here: started on 星海, no linkage)
        self.write(at=datetime.now(timezone.utc))
        self.assertIsNone(self.arrived(runtime(android_account_key=KEY, android_quest_bar=(BAR, 8944))))

    def test_only_the_recorded_name_passes_the_unknown_map_tap(self):
        reader = SimpleNamespace(present=lambda frame: True)
        recorded = (BAR, 8944)
        verdict, _why, shape = move.first_frame_rule(name_only(), reader, None, map_unknown_ok=True, recorded=recorded)
        self.assertEqual((verdict, shape.name, shape.name_only), ("ok", BAR, True))
        # (ii), adopted 12-07: the unknown-map tap and 星海 accept a positively recognised name-only bar without the
        # record (no record, another name, the map known as 星海); what still stops: no evidence, not that tap, and
        # another known map
        for label, obs, record, unknown_ok, map_id in (
                ("no record", name_only(), None, True, None),
                ("another name", name_only("前往别处看看大喵的神秘计划"), recorded, True, None),
                ("map known (starsea)", name_only(), recorded, True, "starsea")):
            with self.subTest(label):
                self.assertEqual(move.first_frame_rule(obs, reader, map_id, map_unknown_ok=unknown_ok,
                                                       recorded=record)[0], "ok")
        cases = {
            "no name-only evidence": (name_only(evidence=False), recorded, True, None),
            "not the unknown-map tap": (name_only(), recorded, False, None),
            "another known map": (name_only(), recorded, True, "miraland"),
        }
        for label, (obs, record, unknown_ok, map_id) in cases.items():
            with self.subTest(label):
                verdict, _why, _shape = move.first_frame_rule(obs, reader, map_id, map_unknown_ok=unknown_ok,
                                                              recorded=record)
                self.assertEqual(verdict, "stop")
        # the recorded name passes whatever its words (the narrowing's fourth form); a near record never
        for name in ("前往银岸沙滩找大喵对话", "寻找唱诗蓝龙"):
            with self.subTest(name=name):
                self.assertEqual(move.first_frame_rule(name_only(name), reader, None, map_unknown_ok=True,
                                                       recorded=(name, 1018))[0], "ok")
                self.assertEqual(move.first_frame_rule(name_only(name), reader, None, map_unknown_ok=True,
                                                       recorded=(name, 150))[0], "stop")
        # a distance row is not a name-only bar: the record plays no part (the far bar's own rule applies)
        with_distance = far_obs()
        self.assertEqual(move.first_frame_rule(with_distance, reader, None, map_unknown_ok=True,
                                               recorded=recorded)[0], "ok")
        self.assertEqual(move.first_frame_rule(far_obs(150), reader, None, map_unknown_ok=True,
                                               recorded=recorded)[0], "stop")

    def test_the_refusal_says_what_the_maintainer_can_do(self):
        for words in ("换一个追踪的任务", "取消追踪", "显示距离的那张地图"):
            self.assertIn(words, move.NAME_ONLY_DENIED)
        verdict, why, _shape = move.first_frame_rule(name_only(), SimpleNamespace(present=lambda f: True), "miraland")
        self.assertEqual((verdict, why), ("stop", move.NAME_ONLY_DENIED))  # off 星海 ((ii), adopted: 星海 accepts)


class FlowTests(DataDir):
    """Through the map flow of android.teleport with the test harness of the test_android_teleport_*.py files."""

    def run_transport(self, game, io):
        rt = tt.scripted_rt(game)
        rt.android_account_key = KEY
        io.ledger = rt  # the run's own ledger, as RuntimeIo.observe applies it
        with tt.patched(game):
            tp = tt.teleporter(rt, io=io)
            try:
                return tp.transport(tt.HUB), rt, None
            except (Stop, tt.pages.FrameMismatch, tt.pages.GuardRefusal) as error:
                return None, rt, error

    def far_io(self, frames=40):
        return tt.HudIo(regions=[(BAR, move.TRACKER_DISTANCE)] * frames, distances=[8944] * frames)

    def test_the_look_run_on_miraland_writes_the_record_before_the_teleport_and_keeps_it_on_a_later_stop(self):
        # the region is read on the map opened from the HUD, before the switch; then 地图切换 has no 星海 and
        # nothing to collapse: the run stops before any drag or 传送, the record written
        game = tt.Game(region="微风绿野", menu_has_chevron=False)
        result, rt, error = self.run_transport(game, self.far_io())
        self.assertIsInstance(error, Stop)
        self.assertNotIn("teleport", game.taps)
        data = self.stored()
        self.assertEqual((data["name"], data["metres"], data["map"]), (BAR, 8944, "miraland"))
        self.assertIsNone(far_bar.unwritten_note(rt))

    def test_a_stop_before_the_card_is_read_writes_nothing_and_says_a_rerun_is_safe(self):
        game = tt.Game(region="微风绿野")
        rt = tt.scripted_rt(game)
        rt.android_account_key = KEY
        move.bar_ledger(rt, far_obs())  # kept on the HUD frame before the minimap tap
        self.assertIsNone(self.stored())
        self.assertEqual(far_bar.unwritten_note(rt), far_bar.UNWRITTEN)
        self.assertIn("再跑一次是安全的", far_bar.UNWRITTEN)
        far_bar.forget_map(rt)  # once a teleport went out, the note no longer applies
        self.assertIsNone(far_bar.unwritten_note(rt))

    def test_a_restart_on_starsea_with_the_record_opens_the_map_and_reaches_the_teleport(self):
        self.write(at=datetime.now(timezone.utc))
        game = tt.Game(region="星海")
        io = tt.HudIo(regions=[(BAR,)] * 40, name_only=[True] * 40)
        result, rt, error = self.run_transport(game, io)
        self.assertIsNone(error, error)
        self.assertEqual(game.taps[0], "minimap")
        self.assertIn("teleport", game.taps)
        # without the record the same start now opens the map too ((ii), adopted 12-07: the unknown-map tap needs
        # no record; the map card must still show 星海)
        self.path().unlink()
        game = tt.Game(region="星海")
        result, rt, error = self.run_transport(game, tt.HudIo(regions=[(BAR,)] * 40, name_only=[True] * 40))
        self.assertIsNone(error, error)
        self.assertEqual(game.taps[0], "minimap")
        # and with the map opening on another region: no 星海 card check any more (adopted 12-07: the map flow does
        # not move the character), the flow switches to 星海 and teleports
        game = tt.Game(region="纪念山地")
        result, rt, error = self.run_transport(game, tt.HudIo(regions=[(BAR,)] * 40, name_only=[True] * 40))
        self.assertIsNone(error, error)
        self.assertIn("teleport", game.taps)

    def test_the_opened_map_needs_no_starsea_card_any_more(self):
        # adopted 12-07: the name-only card check is gone with the bar's part in the map flow
        self.assertFalse(hasattr(teleport.Teleport, "_name_only_card"))
        self.write(at=datetime.now(timezone.utc))
        game = tt.Game(region="微风绿野")  # the record's own map shows: the map stays open for the flow
        rt = tt.scripted_rt(game)
        rt.android_account_key = KEY
        io = tt.HudIo(regions=[(BAR,)] * 40, name_only=[True] * 40)
        io.ledger = rt
        with tt.patched(game):
            look = tt.teleporter(rt, io=io).open_map(None)
        self.assertEqual((game.taps, look.state), (["minimap"], "map"))


if __name__ == "__main__":
    unittest.main()
