"""The per-account record of a far quest bar (walking track; the orchestrator's 2026-12-05 decision, the third
deliberate narrowing of move review round 1 item 1).

What it asserts: the quest step with exactly this name showed its distance (at least move.QUEST_MIN_DISTANCE_M) on that
map, so its objective is on that map. The same-run linkage (move.note_teleport / confirm_link) needs the far reading
in the same run; the daily loop ends on 星海, so the next run starts there with a name-only bar and would be refused.
This record carries the reading across runs:

- Written (or refreshed) whenever a walking-track run keeps a far bar in its ledger (move.bar_ledger) and knows, by
  positive evidence, the map the character is on (note_map): the region card read on the map opened from that place
  (android.teleport.Teleport.transport, before any switch; a region of resource/navigation/checkpoints.json belongs
  to exactly one map), or a walk's trusted hinted minimap fix (move.Walker._first_fix). An unhinted minimap search is
  not used: on the saved 2026-12-05 奇迹大陆 frames it named the map on 6 of 26 (lead 19's offline pass). The account
  comes from the run's own identification (set_account: android.account.identify, nothing sent); without one nothing
  is written or read.
- Used (recorded / unknown_map_bar) only for a name-only bar of exactly this name, its words not judged (the far
  bar's narrowing in its fourth form, 2026-12-05 21:45; move.first_frame_rule): through a teleport of the run's own whose arrival a trusted
  minimap fix confirms (move.note_teleport builds the linkage from the record when the run kept no far bar itself and
  the record's map is not the destination's), and for the one tap that opens the map while the map is not known (it
  commits nothing; the map's first frame must then show the 星海 card, android.teleport.Teleport.open_map, and the
  record's map must not be 星海).
- No game-day limit (what it asserts does not change overnight; it ends when the name changes): EXPIRY_DAYS after the
  last far reading, refreshed on every one. A record dated in the future (beyond FUTURE_SLACK_S) is ignored.

The file: config/android/accounts/<key>/far_quest_bar.json in the data directory (android.account.record_path), JSON
{"schema_version": 1, "scope": "android_game_account", "account": key, "name", "metres", "map", "at"}.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json

RECORD_NAME = "far_quest_bar.json"
EXPIRY_DAYS = 7
FUTURE_SLACK_S = 600
REFRESH_S = 60  # a reading equal to the one written less than this ago is not written again


def _now():
    return datetime.now(timezone.utc)


def set_account(rt, key) -> None:
    """The game account the run identified (android.account Binding.key); records are read and written for it only."""
    rt.android_account_key = key


def _place(rt) -> int:
    """Which stay of the run the character is in: 0 until the run's first teleport, one more after each."""
    return getattr(rt, "android_place", 0)


def note_bar(rt) -> None:
    """move.bar_ledger kept a far bar on this frame: it belongs to the current stay (a bar read before a teleport is
    never written for the map known after it)."""
    rt.android_bar_place = _place(rt)
    refresh(rt)


def note_map(rt, map_id) -> None:
    """The run knows positively that the character is on ``map_id`` in the current stay (see the module's
    docstring); a far bar kept in this stay is written for it."""
    rt.android_map_seen = map_id  # cleared by forget_map at the run's next teleport
    refresh(rt)


def forget_map(rt) -> None:
    """The run's own teleport went out: a new stay begins; the map and the far bar of the last one are not paired."""
    rt.android_place = _place(rt) + 1
    rt.android_map_seen = None


def _path(rt):
    from android.account import record_path
    from android.paths import DATA_ROOT
    key = getattr(rt, "android_account_key", None)
    if key is None:
        return None, None
    try:
        return key, record_path(DATA_ROOT, key, RECORD_NAME)
    except ValueError:
        return None, None


def refresh(rt, now=None) -> bool:
    """Write the run's far bar (rt.android_quest_bar, kept by move.bar_ledger: note_bar) for the map the run knows it
    is on (note_map), both in the current stay (between two of the run's teleports), and its account (set_account),
    when all are there. True when written."""
    bar = getattr(rt, "android_quest_bar", None)
    map_id = getattr(rt, "android_map_seen", None)
    key, path = _path(rt)
    if bar is None or map_id is None or path is None or getattr(rt, "android_bar_place", None) != _place(rt):
        return False
    now = now or _now()
    entry = (key, bar[0], int(bar[1]), map_id)
    last = getattr(rt, "android_far_written", None)
    if last is not None and last[0] == entry and (now - last[1]).total_seconds() < REFRESH_S:
        return False
    from file_io import write_json
    try:
        write_json(path, {"schema_version": 1, "scope": "android_game_account", "account": key, "name": bar[0],
                          "metres": int(bar[1]), "map": map_id, "at": now.isoformat(timespec="seconds")})
    except OSError:
        return False  # not written: a later run on another map refuses as without a record
    rt.android_far_written = (entry, now)
    if not getattr(rt, "android_glyph_written", False):
        note_glyph(rt, getattr(rt, "android_bar_glyph", None), now)  # the run's own exact-read glyph, same name only
    return True


UNWRITTEN = ("这次读到了很远的任务栏，但在读到大地图上的地区卡片之前就停下了，所以没有写下任务栏记录；"
             "还没有传送，角色仍在原来的地图上，从同一个地方再跑一次是安全的")


def unwritten_note(rt):
    """UNWRITTEN when this run kept a far bar but stopped before writing it, with no teleport of its own sent yet
    (the look run's stop message); None otherwise."""
    if getattr(rt, "android_quest_bar", None) is None or getattr(rt, "android_far_written", None) is not None \
            or _place(rt) != 0:
        return None
    return UNWRITTEN


def recorded(rt, now=None):
    """``(name, metres, map_id)`` of the account's record when it is valid, not expired and not future-dated; None
    otherwise (no account identified, no file, anything unreadable)."""
    from android.move import QUEST_MIN_DISTANCE_M
    from android.paths import RESOURCE_ROOT
    from navigation.models import maps
    key, path = _path(rt)
    if path is None or not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        name, metres, map_id = data["name"], data["metres"], data["map"]
        at = datetime.fromisoformat(data["at"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not (data.get("schema_version") == 1 and data.get("account") == key and isinstance(name, str) and name
            and type(metres) is int and metres >= QUEST_MIN_DISTANCE_M and isinstance(map_id, str)
            and at.tzinfo is not None):
        return None
    if map_id not in maps(RESOURCE_ROOT / "resource") and map_id not in UNBUNDLED_MAPS:
        return None
    now = now or _now()
    if at > now + timedelta(seconds=FUTURE_SLACK_S) or now - at > timedelta(days=EXPIRY_DAYS):
        return None
    return name, metres, map_id


def unknown_map_bar(rt):
    """``(name, metres)`` for move.first_frame_rule's ``recorded`` on the one tap that opens the map while the map is
    not known: the record, unless it names 星海 (the opened map must then show the 星海 card: Teleport.open_map)."""
    from android.teleport import STARSEA_MAP
    record = recorded(rt)
    if record is None or record[2] == STARSEA_MAP:
        return None
    return record[0], record[1]


# The quest name's stored glyph (the 2026-12-07 screen rule's fallback, move.settle_start): written beside the record
# only by a run that started with move.START_EXACT exact reads of the record's own name (move.BarGlyph source "run"),
# its pixels only (the name's bright glyph pixels, the rest pure green; nothing of either UID area: the window lies in
# the quest tracker). Used only while the record is valid (recorded: same account, not expired, not future-dated) and
# names the same quest, and the glyph itself is at most EXPIRY_DAYS old: it expires and is voided with the record.
# GLYPH_SCHEMA 2: the mask is the strokes only (move.glyph_strokes, 12-07 lead 35); a glyph stored before it (schema 1,
# which may hold the bright ground behind the name) is never used.
GLYPH_SCHEMA = 2
GLYPH_NAME = "far_quest_bar_glyph.json"
GLYPH_IMAGE = "far_quest_bar_glyph.png"


def note_glyph(rt, ref, now=None) -> bool:
    """Store ``ref`` (move.BarGlyph built from this run's exact reads) when the account's valid record names the same
    quest. True when written."""
    if ref is None or getattr(ref, "source", None) != "run":
        return False
    record = recorded(rt, now)
    key, path = _path(rt)
    if record is None or path is None or record[0] != ref.name:
        return False
    import cv2
    import numpy as np
    image = ref.median.copy()
    image[~ref.mask] = (0, 255, 0)
    clash = ref.mask & np.all(image == np.array((0, 255, 0), np.uint8), axis=2)
    image[clash, 1] = 254
    ok, data = cv2.imencode(".png", image)
    if not ok:
        return False
    now = now or _now()
    from file_io import write_json
    try:
        (path.parent / GLYPH_IMAGE).write_bytes(data.tobytes())
        write_json(path.parent / GLYPH_NAME, {"schema_version": GLYPH_SCHEMA, "scope": "android_game_account",
                                              "account": key,
                                              "name": ref.name, "lines": list(ref.lines),
                                              "origin": [int(v) for v in ref.origin],
                                              "last": [int(v) for v in ref.last],
                                              "at": now.isoformat(timespec="seconds")})
    except OSError:
        return False
    rt.android_glyph_written = True
    return True


def stored_glyph(rt, now=None):
    """The account's stored glyph (move.BarGlyph, source "record") while the record is valid and names the same quest
    and the glyph is at most EXPIRY_DAYS old; None otherwise (anything missing or unreadable)."""
    record = recorded(rt, now)
    key, path = _path(rt)
    if record is None or path is None:
        return None
    try:
        data = json.loads((path.parent / GLYPH_NAME).read_text(encoding="utf-8-sig"))
        at = datetime.fromisoformat(data["at"])
        name, lines, origin, last = data["name"], data["lines"], data["origin"], data["last"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    now = now or _now()
    if not (data.get("schema_version") == GLYPH_SCHEMA and data.get("account") == key and name == record[0]
            and isinstance(lines, list) and lines and "".join(map(str, lines)) == name
            and isinstance(origin, list) and len(origin) == 2 and isinstance(last, list) and len(last) == 4
            and at.tzinfo is not None) \
            or at > now + timedelta(seconds=FUTURE_SLACK_S) or now - at > timedelta(days=EXPIRY_DAYS):
        return None
    import cv2
    import numpy as np
    try:
        raw = np.fromfile(str(path.parent / GLYPH_IMAGE), dtype=np.uint8)
    except OSError:
        return None
    image = cv2.imdecode(raw, cv2.IMREAD_COLOR) if raw.size else None
    if image is None:
        return None
    mask = ~np.all(image == np.array((0, 255, 0), np.uint8), axis=2)
    from android.move import GLYPH_MIN_PX, BarGlyph
    if int(mask.sum()) < GLYPH_MIN_PX:
        return None
    return BarGlyph(name, tuple(map(str, lines)), (int(origin[0]), int(origin[1])), image, mask,
                    tuple(int(v) for v in last), "record")


# Risk 557 (the orchestrator 12-11 23:2x): the account's 星海 reference, a second place where the same kind of glyph is
# written, independent of the far-bar record (on 星海 the tracked quest shows its name only, and the record may name an
# earlier quest): written by move.note_name_only (a start burst on 星海 that read the name whole on all of its frames,
# name-only, the frames agreeing with the reference), stored with its name and its display text (the punctuation that
# move.name_parts splits at); replaced only by the same procedure (a new name included); at most EXPIRY_DAYS old.
# Used only by move.name_only_start, for that name.
NAME_ONLY_GLYPH_NAME = "starsea_quest_bar_glyph.json"
NAME_ONLY_GLYPH_IMAGE = "starsea_quest_bar_glyph.png"


def note_name_only_glyph(rt, ref, now=None) -> bool:
    """Store ``ref`` (move.BarGlyph with its display text) as the account's 星海 reference. True when written."""
    key, path = _path(rt)
    if ref is None or path is None or not getattr(ref, "display", "") or not ref.name:
        return False
    import cv2
    import numpy as np
    image = ref.median.copy()
    image[~ref.mask] = (0, 255, 0)
    clash = ref.mask & np.all(image == np.array((0, 255, 0), np.uint8), axis=2)
    image[clash, 1] = 254
    ok, data = cv2.imencode(".png", image)
    if not ok:
        return False
    now = now or _now()
    from file_io import write_json
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        (path.parent / NAME_ONLY_GLYPH_IMAGE).write_bytes(data.tobytes())
        write_json(path.parent / NAME_ONLY_GLYPH_NAME, {"schema_version": GLYPH_SCHEMA, "scope": "android_game_account",
                                                        "account": key, "name": ref.name, "display": ref.display,
                                                        "lines": list(ref.lines),
                                                        "origin": [int(v) for v in ref.origin],
                                                        "last": [int(v) for v in ref.last],
                                                        "at": now.isoformat(timespec="seconds")})
    except OSError:
        return False
    return True


def name_only_glyph(rt, now=None):
    """The account's 星海 reference (move.BarGlyph, source "name_only", with its display text) while at most
    EXPIRY_DAYS old and of this account; None otherwise (anything missing or unreadable)."""
    key, path = _path(rt)
    if path is None:
        return None
    try:
        data = json.loads((path.parent / NAME_ONLY_GLYPH_NAME).read_text(encoding="utf-8-sig"))
        at = datetime.fromisoformat(data["at"])
        name, display, lines, origin, last = data["name"], data["display"], data["lines"], data["origin"], data["last"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    now = now or _now()
    from android.move import GLYPH_MIN_PX, BarGlyph, tracker_name
    if not (data.get("schema_version") == GLYPH_SCHEMA and data.get("account") == key and isinstance(name, str) and name
            and isinstance(display, str) and tracker_name(display) == name
            and isinstance(lines, list) and lines and "".join(map(str, lines)) == name
            and isinstance(origin, list) and len(origin) == 2 and isinstance(last, list) and len(last) == 4
            and at.tzinfo is not None) \
            or at > now + timedelta(seconds=FUTURE_SLACK_S) or now - at > timedelta(days=EXPIRY_DAYS):
        return None
    import cv2
    import numpy as np
    try:
        raw = np.fromfile(str(path.parent / NAME_ONLY_GLYPH_IMAGE), dtype=np.uint8)
    except OSError:
        return None
    image = cv2.imdecode(raw, cv2.IMREAD_COLOR) if raw.size else None
    if image is None:
        return None
    mask = ~np.all(image == np.array((0, 255, 0), np.uint8), axis=2)
    if int(mask.sum()) < GLYPH_MIN_PX:
        return None
    return BarGlyph(name, tuple(map(str, lines)), (int(origin[0]), int(origin[1])), image, mask,
                    tuple(int(v) for v in last), "name_only", display)


# Game 3.0's 西西亚 map: upstream names its regions in agent/map_mask/service.py (UNSUPPORTED_REGIONS["cicia"], copied
# here as data: the Android process imports no upstream map module) as a map whose tiles and checkpoints are not
# bundled. On the device (2026-12-05 22:09, lead 21) the map opened from the character's place showed the card
# 「西西亚城」 with its dropdown: positive evidence of that map, so a far bar read there is recorded for "cicia"
# (UNBUNDLED_MAPS: a record's map need not have tiles; it is only compared with the map a run is on or goes to).
CICIA = "cicia"
CICIA_REGIONS = (
    "西西亚", "西西亚城", "茜尔梅斯", "浊息之沼",
    "珀索德菈湾", "瓦芙洛尔村", "白日梦艺术之家", "女王十字中央车站",
    "西西亚艺术学院", "瑟薇兰庭园", "柯尔蒂河", "勒芙莱艺术博物馆",
    "复调环岛", "艾图瓦勒街区", "银岸沙滩", "瑟希莉尔广场", "乐佳朵街区",
    "佩黎赫步行街", "爱可拉音乐厅", "蒙克莱坡地", "萨凡特广场", "瑰庭南岸",
    "丽维埃拉街", "里耶颂大桥", "阿蕾格斯岛", "右岸蓝调街区", "蒂多尼村",
    "迷岸雾林", "浊息之沼观测站", "浊息之沼晶石矿洞", "迷失之冠", "晦水浅泽",
    "表达之冠", "创想之地", "神思博艺馆", "颂歌圣厅废墟", "旧轨安睡地",
    "原质炼金工坊", "溯生炼金院", "露珀之家", "创造之冠", "淬心试炼台",
    "美学之树", "澄净之冠", "生机温室", "静祷麦丘", "拾星滩", "瓦蕾尔大酒店",
    "启思广场", "甘露苗圃", "圣律之冠", "坠星之地", "残光之冠", "灰幕庄园",
)
UNBUNDLED_MAPS = frozenset({CICIA})
# Regions a card showed on the device that checkpoints.json does not list (teleport.SURVEY_REGIONS), with their map:
# 纪念山地 was listed under the province 心愿原野 next to 花愿镇 and 微风绿野 in 地图切换 (map survey, 2026-11-26);
# the 西西亚 regions above.
SURVEY_REGION_MAPS = {"纪念山地": "miraland", **{region: CICIA for region in CICIA_REGIONS}}


def region_map(region):
    """The map id whose checkpoints list ``region`` (each region belongs to exactly one map) or SURVEY_REGION_MAPS
    names, else None."""
    if not region:
        return None
    if region in SURVEY_REGION_MAPS:
        return SURVEY_REGION_MAPS[region]
    from android.paths import RESOURCE_ROOT
    data = json.loads((RESOURCE_ROOT / "resource" / "navigation" / "checkpoints.json").read_text(encoding="utf-8"))
    owners = {map_id for map_id, points in data["maps"].items() for record in points if record.get("region") == region}
    return owners.pop() if len(owners) == 1 else None
