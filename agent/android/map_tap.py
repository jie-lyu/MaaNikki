"""The minimap tap that opens the map: its screen rule (map_input_rule, moved here from move) and risk 566's two
exceptions for it alone (orchestrator 2026-12-15 19:04 and 19:15, lead 144). A leaf: move re-exports what it uses.

Starting next to an NPC (12-15 18:58, a town on the mainland; lead 140's noon frames at the same spot): the game shows
its interaction prompt 「对话」 in the prompt column (the hexagon icon, the word, the gold line), and move.classify
refuses every frame with an action word outside the tracker (ACTION_REASON). At the same spot the minimap's chevron
touches a teal map icon through the camera cone's 1-2 px edge, so its plain reading fails (risk 734's phenomenon; the
account gate reads the opened mask since d5c7601b). For the map-opening tap only (Teleport.clean_hud with bar=False),
map_tap_view lets through:
- B: a frame whose only action word is one prompt reading exactly TALK_WORD, wholly inside the prompt column and
  structurally recognised (walk_contacts.prompt_verdict: one row, the icon and the gold line), at least
  TALK_MINIMAP_MIN_PX from the minimap's pivot; it is a "hud_prompt" with that prompt, so Teleport.prompt_clear still
  keeps it off the tap's disc. Other words (拾取, 查看 are prompts already; 交谈, ...) stay refused until seen;
- C: the chevron found only on the opened mask (minimap.chevron_at_pivot(opened=True)) when every other HUD element
  passes (walk_hud.missing empty), the account gate's condition.
Every other clause of classify and of map_input_rule holds as before. classify's verdict does not change for anybody:
the frame stays "other" (ACTION_REASON) or the transition (HUD_HIDDEN, minimap) for the walker, the bell, every other
tap and every wait; only Verdict.map_tap carries what this tap may see. Nothing is ever sent at or near the prompt.
"""
from dataclasses import replace

from android import walk_hud
from android.minimap import CENTER, chevron_at_pivot
from android.walk_contacts import PROMPT_COLUMN
from android.walk_text import HUD_REGIONS, _glyph

MOVE_KINDS = ("hud", "hud_prompt")  # the classes a step may be decided on
TRANSITION = "transition"
HUD_HIDDEN = "大世界的界面没有完整露出"
ACTION_WORDS = ("点击", "点按", "继续", "跳过", "领取", "确认", "选择", "对话", "开始", "完成")
ACTION_REASON = "画面上有要人点的文字（点击、继续、跳过、领取、确认一类）"
# Tap prompts never part of a quest name: a name-only bar reading one is not accepted by (ii) (lead 31's own narrowing;
# 对话/交谈 cannot be listed: 「与梅琳和爱斯黛拉对话」 is a real quest shown name-only on 星海, 12-01)
TAP_WORDS = ("点击", "点按")
TALK_WORD = "对话"
# the prompt's extent on the live frames of the spot (12-15 18:58 and lead 140's 12:09-12:19): x 748-996, y 324-360,
# 625 px from the pivot at its nearest; the column itself (PROMPT_COLUMN, x >= 735) lies >= 580 px away
TALK_MINIMAP_MIN_PX = 450
CHEVRON_HIDDEN = f"{HUD_HIDDEN}（minimap）"  # classify's transition when only the chevron's plain reading failed


def _overlaps(box, area) -> bool:
    x, y, w, h = box
    return x < area[2] and area[0] < x + w and y < area[3] and area[1] < y + h


def talk_alone(hits, column) -> bool:
    """classify's question (B), before the frame's other clauses: the action-word rows outside the tracker (``hits``:
    merged (extent, text)) are exactly one, reading exactly TALK_WORD and lying wholly inside PROMPT_COLUMN, and the
    rows centred in the column (``column``: [(text, box)]) are exactly one, reading the same. Its shape is judged
    after the other clauses (classify's prompt_verdict); without that shape nothing is kept."""
    if len(hits) != 1 or len(column) != 1 or hits[0][1].strip() != TALK_WORD or column[0][0].strip() != TALK_WORD:
        return False
    (x0, y0, x1, y1), (cx0, cy0, cx1, cy1) = hits[0][0], PROMPT_COLUMN
    return cx0 <= x0 and cy0 <= y0 and x1 <= cx1 and y1 <= cy1


def _far(extent) -> bool:
    x0, y0, x1, y1 = extent
    dx, dy = max(x0 - CENTER[0], 0, CENTER[0] - x1), max(y0 - CENTER[1], 0, CENTER[1] - y1)
    return (dx * dx + dy * dy) ** 0.5 >= TALK_MINIMAP_MIN_PX


class MapTapReader:
    """The minimap reader as the map-opening tap's rule and its confirming frame use it (C; GPT round 1 must-fix: both
    asked the plain MinimapReader.present): present on the reader's own reading, else on the opened mask when every
    other HUD element passes (walk_hud.missing empty, account.hud_hidden's condition). Nothing else uses it."""

    def __init__(self, reader):
        self.reader = reader

    def present(self, frame) -> bool:
        return self.reader.present(frame) or (frame is not None and not walk_hud.missing(frame)
                                              and chevron_at_pivot(frame, opened=True))


def map_tap_view(obs):
    """``obs`` as the map-opening tap sees it (Teleport.clean_hud with bar=False, before map_input_rule and
    prompt_clear): classify's transition for the chevron alone with the opened reading (C) becomes "hud" (or
    "hud_prompt" with the column's prompt); its ACTION_REASON refusal that kept the one 「对话」 prompt (B, with or
    without C) becomes "hud_prompt" with that prompt, when far from the minimap. Anything else is returned unchanged
    (Verdict.map_tap None: classify kept nothing)."""
    kind, tap = getattr(obs, "bar_refused", None) or obs.kind, getattr(obs, "map_tap", None)
    if tap is None:
        return obs
    if kind == TRANSITION and obs.reason == CHEVRON_HIDDEN:
        return replace(obs, kind="hud_prompt" if tap else "hud", prompts=tap, bar_refused=None)
    if kind == "other" and obs.reason == ACTION_REASON and len(tap) == 1 and _far(tap[0]):
        return replace(obs, kind="hud_prompt", prompts=tap, bar_refused=None)
    return obs


def map_input_rule(obs, reader):
    """The supplement to (ii) (the maintainer 2026-12-07 10:48, "(ii) 加补充"): what the minimap tap and the map flow's
    waits (Teleport.clean_hud with bar=False, Teleport.hud_verdict with bar=False) need of an open-world frame. The
    quest bar's name rule exists so that the walk does not carry the character into a quest's trigger; opening the map,
    the taps on the map page and the teleport do not move the character through the world, so the bar's name evidence
    (the record, the linkage, the name-only acceptance, the start burst, the far bar's ledger) gates joystick gestures
    and the bell only. Kept here: the HUD positively recognised and exposed (classify: stop screens and blocking
    structure "other", a transition waited through), the minimap chevron at its pivot, and nothing in the tracker
    reading as a tap prompt (TAP_WORDS, an overlay glyph over the tracker). A frame the ledger refused (bar_refused)
    is judged by its own kind. ``(verdict, reason, None)`` like first_frame_rule."""
    kind = getattr(obs, "bar_refused", None) or obs.kind
    if kind == "blank":
        return "wait", "没有拿到截图", None
    if kind == TRANSITION:
        return "wait", obs.reason or HUD_HIDDEN, None
    if kind not in MOVE_KINDS:
        return "stop", f"画面不是干净的大世界（{obs.reason or '认不出的画面'}）", None
    if not reader.present(obs.frame):
        return "stop", "没有在默认位置认出小地图（界面布局可能改过，或被挡住了）", None
    tracker = dict(HUD_REGIONS)["tracker"]
    if any(word in str(entry) for entry, _box in getattr(obs, "tracker_rows", ()) or () for word in TAP_WORDS) \
            or any(word in str(entry) for entry in obs.regions for word in TAP_WORDS) \
            or any(_glyph(text) for text, box in getattr(obs, "raw", ()) or () if _overlaps(box, tracker)):
        return "stop", "任务栏的位置上有要人点的文字或标记", None
    return "ok", "", None
