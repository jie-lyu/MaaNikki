"""Taps and swipes on a recognised page of the Android client, with the same rules as the named actions (actions.py):

decided on one focus-confirmed frame, refused unless that frame is positively the expected page and the target is
recognised on it, refused when the point lies on or next to text that spends, deletes or commits (删除, 购买, ...),
confirmed on a fresh frame (same page, same title, target within a few pixels) and sent with that fresh frame as its
source. A screen that is not the expected one sends nothing."""
from __future__ import annotations

import json
import re
import time

from android import actions
from android.device import decision_deadline, device_input, frame_dispatched
from android.uid_scrub import uid_shaped

FORBIDDEN = "MaaNikki_Android_Forbidden"
FORBIDDEN_MARGIN = 40  # pixels around the tap point that may not hold a forbidden word
# The words of MaaNikki_Android_Forbidden's ``expected`` (a test keeps the two equal), to locate a word inside a row.
FORBIDDEN_WORDS = "删除|购买|充值|共鸣|确认退出|解锁.*颂歌|悠远颂歌|恢复默认|¥|￥|兑换钻石|获取|开通|退出登录|切换账号|注销"
HUD_LABELS = tuple(actions.HUD_ROW_TEXT.split("|"))
# The full-frame OCR reads a frame shares (frame_recognizer): pipeline nodes identical but for ``expected`` (OCR on
# the whole frame [0, 0, 1280, 720], no other parameter: a test holds the nodes to exactly that and to these patterns).
# On one frame they are answered from a single OCR of FORBIDDEN whose ``expected`` is all their patterns.
SHARED_TEXT = {
    FORBIDDEN: FORBIDDEN_WORDS,
    "MaaNikki_Android_DigWords": "再次挖掘|选择物资|消耗|^\\s*[!！]?\\s*挖\\s*掘\\s*[!！?？.。…~～]*\\s*$|小时|加速|立即完成|收获|开始挖掘|领取",
    "MaaNikki_Android_DigHarvestLike": "收获|领取|可收|完成|再次挖掘",
}
# One alternation of all of them, as forbidden_word_near widens FORBIDDEN's ``expected`` for a task's own words.
SHARED_EXPECTED = "|".join(SHARED_TEXT.values())


class PageMismatch(actions.ScreenUnrecognised):
    """The frame is not the page the step expects (or its target is not on it). ``frame``: the frame that refused,
    when known (the caller saves it)."""
    frame = None


class FrameMismatch(PageMismatch):
    """A tap frame is not what the tap needs and the tap is not tried again: the frame itself (``screen``,
    ``frame``, ``recognize``) goes to the caller to decide on or keep as evidence; nothing was sent."""

    def __init__(self, reason, screen, frame, recognize):
        super().__init__(reason)
        self.screen, self.frame, self.recognize = screen, frame, recognize


class LayerMismatch(FrameMismatch):
    """A tap frame of tap_on_layer is not the layer."""


class GuardRefusal(PageMismatch):
    """A forbidden word lies next to the point: the task stops all input (no navigation afterwards either).
    ``frame``: the frame the word was read on, when known (the caller saves it). The message is fixed (it reaches
    the user); ``row``, the OCR'd line that refused, belongs in the diagnostic only (``detail``)."""

    def __init__(self, reason, frame=None, row=None):
        super().__init__(reason)
        self.frame, self.row = frame, row

    @property
    def detail(self) -> str:
        return f"{self}（读到「{self.row}」）" if self.row else str(self)


class DuplicateLogin(GuardRefusal):
    """The game's 「重复登录提醒」 is on ``frame`` (actions.duplicate_login: the account was logged in elsewhere and the
    emulator's session is disconnected). Raised wherever a task classifies a frame (screen_now, to_hud's first look,
    a shortcut's confirming frame read by actions.confirm_shortcut), it stops the task at once: nothing sent,
    nothing retried, no way back afterwards (a GuardRefusal, so every task's stop handler saves ``frame`` and reports
    the fixed ``reason``; its check not run: DUPLICATE_UNCHECKED_STOP, risk 726). Its ✕ and 确认 are never tapped."""

    def __init__(self, frame=None, reason=actions.DUPLICATE_LOGIN_STOP):
        super().__init__(reason, frame)


def refuse_duplicate_login(screen, frame) -> None:
    """DuplicateLogin with ``frame`` when ``screen`` (read_screen on it) is the 「重复登录提醒」, or when that check could
    not run (its own message), so no reader of a task ever takes such a frame (risk 726)."""
    if screen is not None and screen.kind == actions.DUPLICATE_LOGIN_KIND:
        raise DuplicateLogin(frame)
    if screen is not None and screen.reason == actions.DUPLICATE_UNCHECKED_STOP:
        raise DuplicateLogin(frame, screen.reason)


GUARD_TAP = "要点的地方旁边有危险按钮，没有点，任务停止"
GUARD_SWIPE = "要滑动的地方旁边有危险按钮，没有滑动，任务停止"


def diagnostic_reason(error) -> str:
    """What a failure scene records for ``error``: a guard refusal's row too (never shown to the user)."""
    return getattr(error, "detail", None) or str(error)


def screen_now(rt):
    """``(screen, frame, recognize)`` on a fresh focus-confirmed frame; frame is None when the run stopped. A frame
    showing the 「重复登录提醒」 raises DuplicateLogin with it instead: every wait, tap frame and start look of a task
    comes through here, so that screen stops the task before any caller's tolerance or decision sees it."""
    frame = rt._fresh_device_frame()
    if frame is None:
        return None, None, None
    recognize = frame_recognizer(rt._recognizer_on(frame))
    screen = actions.read_screen(recognize)
    refuse_duplicate_login(screen, frame)
    return screen, frame, recognize


LINE_BREAKS = re.compile("[\n\r\f\v\u0085\u2028\u2029]")


def _origin(row):
    box = getattr(row, "box", None) or ()
    return tuple(int(v) for v in box[:2]) if len(box) >= 2 else (id(row),)


class SharedText:
    """One SHARED_TEXT node's answer taken from the frame's single shared OCR: the rows that node's own ``expected``
    keeps, in the order the shared read returned them, the first of them as the best (MaaFramework's default
    ``index`` 0 over the same ordering)."""

    def __init__(self, rows):
        self.filtered_results = rows
        self.best_result = rows[0] if rows else None
        self.box = getattr(self.best_result, "box", None)
        self.hit = bool(rows)


def frame_recognizer(recognize):
    """``recognize`` for one frame, with each (node, override) recognised once (later calls get the first call's
    result when it ran and hit or read something: kept) and the SHARED_TEXT nodes, asked without an
    override, answered from one OCR of FORBIDDEN whose ``expected`` is SHARED_EXPECTED: each node gets
    exactly the rows its own pattern keeps (re.search, the way MaaFramework's ``expected`` matches), in the shared
    read's order. A row the shared read kept that none of the patterns matches here, or a row holding a line break
    (where ECMAScript's ``.``, ``^`` and ``$`` and Python's differ), means the two matchings may disagree: every
    SHARED_TEXT node then answers None (a check that could not run, which refuses), never a miss. Two rows with the
    same top-left corner (MaaFramework orders rows by it with an unstable sort, so the shared read's order and best
    row could differ from a node's own), or a shared read that read no row at all (a failed inference also misses with
    no rows): each node is then read alone (Codex p7-confirm r1, r2).
    A call with ``image`` (an image made from the frame, account.py) is passed through, never cached."""
    seen = {}

    def kept(result) -> bool:
        """Whether ``result`` may answer a repeat on this frame: it ran and hit, or read something (all_results). A
        miss with no raw result at all may be a failed inference, and a check that could not run (None) may run next
        time: a repeat of either is recognised again, as before (e.g. the shop's deliberate second price check:
        Codex p7-confirm r3, finding 1)."""
        return result is not None and (bool(getattr(result, "hit", False))
                                       or bool(list(getattr(result, "all_results", None) or [])))

    def shared():
        if "shared" in seen:
            return seen["shared"]
        result = recognize(FORBIDDEN, {"expected": SHARED_EXPECTED})
        if result is None:
            return None  # not kept: a later ask reads again
        rows = [row for row in _rows(result) if row is not None] if getattr(result, "hit", False) else []
        texts = [str(getattr(row, "text", "") or "") for row in rows]
        if not kept(result):
            # No row read at all: the inference may have failed (MaaFramework then misses with no rows), and one
            # failed read must not clear every guard at once (Codex p7-confirm r2, finding 2).
            rows = "alone"
        elif any(LINE_BREAKS.search(text) for text in texts) or \
                not all(any(re.search(pattern, text) for pattern in SHARED_TEXT.values()) for text in texts):
            rows = None
        elif len({_origin(row) for row in rows}) != len(rows):
            rows = "alone"
        seen["shared"] = rows
        return rows

    def recognize_once(node, override=None, image=None):
        if image is not None:
            return recognize(node, override, image=image)
        key = (node, json.dumps(override, sort_keys=True, ensure_ascii=False, default=repr) if override else None)
        if key in seen:
            return seen[key]
        if override is None and node in SHARED_TEXT:
            rows = shared()
            if rows == "alone":
                result = recognize(node)
            elif rows is None:
                result = None
            else:
                result = SharedText([row for row in rows
                                     if re.search(SHARED_TEXT[node], str(getattr(row, "text", "") or ""))])
        else:
            result = recognize(node, override) if override else recognize(node)
        if isinstance(result, SharedText) or kept(result):
            seen[key] = result
        return result
    return recognize_once


same_title = actions.same_title


def _squash(text: str) -> str:
    return re.sub(r"\s", "", text or "")


def is_page(screen, title: str) -> bool:
    """A page whose title starts with ``title`` (a page named in code, e.g. 「邮件」 for 「邮件 7/300 i」), whitespace
    aside. A page observed on screen is left by its whole title instead (``exact``, same_title)."""
    return screen is not None and screen.kind == "page" and _squash(screen.title).startswith(_squash(title))


def title_is(text: str, title) -> bool:
    """``text`` (an OCR'd page title) is ``title`` whitespace aside; ``title`` a tuple: any one of its titles (a page
    with a fixed set of whole titles, e.g. photo.TITLES: 「大喵相机」 and 「大喵相机·普通模式」)."""
    return any(same_title(text, one) for one in ((title,) if isinstance(title, str) else title))


def title_name(title) -> str:
    """How messages name a page given by ``title`` (a tuple: its first title)."""
    return title if isinstance(title, str) else title[0]


def is_exactly(screen, title) -> bool:
    """The page titled ``title`` (whitespace aside; a tuple: any one of its titles), e.g. the one observed before its
    back arrow."""
    return screen is not None and screen.kind == "page" and title_is(screen.title, title)


def wait_screen(rt, what: str, done, source, seconds: float, step: float = .4, fade: float = 0):
    """Poll fresh valid frames until ``done(screen, frame, recognize)`` holds and return ``(screen, frame,
    recognize)``. Frames that ``source`` takes (the screen being left) and frames on which nothing at all is
    recognised yet (a transition) are waited through up to ``seconds``; frames of a page or the HUD fading
    (``fading``) only within ``fade`` seconds of the start (none by default); any other frame (another page, the quit
    dialog, a popup, ...) raises FrameMismatch with that frame at once, and so does the time running out (with the
    last frame). None when the run stopped."""
    import time
    start = time.monotonic()
    deadline = start + seconds
    while not rt.stopped:
        screen, frame, recognize = screen_now(rt)
        if frame is None:
            return None
        if rt._frame_still_valid(frame):
            if done(screen, frame, recognize):
                return screen, frame, recognize
            faded = fade > 0 and time.monotonic() - start <= fade and fading(screen, recognize)
            if not (source(screen, frame, recognize) or nothing_recognised(screen, recognize) or faded):
                raise FrameMismatch(f"{what}时出现了不该出现的画面", screen, frame, recognize)
            if time.monotonic() >= deadline:
                raise FrameMismatch(f"{what}超时", screen, frame, recognize)
        rt.pause(step)
    return None


def nothing_recognised(screen, recognize) -> bool:
    """An unrecognised screen on which nothing at all was recognised (no quit title or 取消, no modal close mark, no
    duck, no back arrow, and every one of those checks ran): what a screen in transition looks like. A screen with
    any of them is something else and is not waited through."""
    if screen is None or screen.kind != "unknown":
        return False
    for node in (actions.QUIT_TITLE, actions.QUIT_CANCEL, actions.MODAL_CLOSE, actions.HUD_DUCK, actions.BACK_ARROW):
        result = recognize(node)
        if result is None or actions._hit(result):
            return False
    return True


FADE_ALLOWANCE = 1.5  # seconds after a tap that a page or the HUD may still be fading (fading), where a task allows it


def fading(screen, recognize) -> bool:
    """An unrecognised screen that is a page or the HUD fading in or out, positively: the quit and modal checks ran
    and found nothing, exactly one of the duck and the back arrow is matched and it is dimmed (its lit check ran and
    missed). Game 3.0 device frames ~0.6 s after a tap show this (session 2: HUD -> 美鸭梨 with the menu's arrow and
    title still faint, 奇想日历 -> 每日灵感 likewise, HUD -> 商城 with the HUD dimming as the shop loads). A dialog over a
    page dims it the same way, so a task waits through such frames only briefly right after its tap (``fade``) and
    never decides a tap on one; read_screen keeps them unknown."""
    if screen is None or screen.kind != "unknown":
        return False
    for node in (actions.QUIT_TITLE, actions.QUIT_CANCEL, actions.MODAL_CLOSE):
        result = recognize(node)
        if result is None or actions._hit(result):
            return False
    duck, arrow = recognize(actions.HUD_DUCK), recognize(actions.BACK_ARROW)
    if duck is None or arrow is None or actions._hit(duck) == actions._hit(arrow):
        return False
    found, lit = (duck, actions.HUD_DUCK_LIT) if actions._hit(duck) else (arrow, actions.BACK_ARROW_LIT)
    result = recognize(lit, {"roi": actions._box(found)})
    return result is not None and not actions._hit(result)


def is_modal(screen, title: str) -> bool:
    return screen is not None and screen.kind == "modal" and screen.title.startswith(title)


SCREEN_WORDS = {"page": "页面", "modal": "弹窗"}


def _on_screen(screen, title, exact=False, kind="page") -> bool:
    if kind != "page":
        return is_modal(screen, title)
    return is_exactly(screen, title) if exact else is_page(screen, title)


def _target(screen, recognize, title, node, override, exact=False, kind="page", place=None):
    place = place or f"「{title_name(title)}」{SCREEN_WORDS[kind]}"
    if not _on_screen(screen, title, exact, kind):
        raise PageMismatch(f"当前画面不是{place}")
    result = recognize(node, override) if override else recognize(node)
    if not actions._hit(result):
        raise PageMismatch(f"{place}上找不到要点的东西（{node}）")
    return actions._box(result)


def _rows(result):
    return list(getattr(result, "filtered_results", None) or []) or [getattr(result, "best_result", None)]


def _within_margin(found, box) -> bool:
    x, y, w, h = box
    left, top, right, bottom = x - FORBIDDEN_MARGIN, y - FORBIDDEN_MARGIN, x + w + FORBIDDEN_MARGIN, y + h + FORBIDDEN_MARGIN
    return len(found) == 4 and found[0] < right and left < found[0] + found[2] and found[1] < bottom \
        and top < found[1] + found[3]


def hud_label_row(text: str, box=None) -> bool:
    """Whether an OCR line holds nothing but HUD shortcut labels (the forbidden words in it, 共鸣, among them): OCR
    merges the densely packed label row (「共鸣 奇迹之旅活动大厅…」) and pads a lone 「共鸣」 into its neighbour, so its
    box says little about where the word is. Any other line (购买等级, ¥6, a standalone 「解锁悠远颂歌」) counts whole."""
    if not text.strip():
        return False
    if any(match.group(0) not in HUD_LABELS for match in re.finditer(FORBIDDEN_WORDS, text)):
        return False
    rest = text
    for label in sorted(HUD_LABELS, key=len, reverse=True):
        rest = rest.replace(label, "")
    if not re.sub(r"\s", "", rest):
        return True
    return box is not None and cut_label_row(text, box)


def cut_label_row(text: str, box) -> bool:
    """Risk 716: the label row read as one line whose last label is cut (「共鸣 奇迹之旅活动大厅奇想日历无限之」, 12-11
    16:53, the 「心」 not read; experiment 78, .build/quality/report.txt: this row's segmentation changes on 22 % of
    still-HUD frames). Only: ``box`` (the line's OCR box) inside the label row's band (actions.LABEL_ROW); the text,
    spaces ignored, consecutive labels of actions.HUD_LABEL_ROW in their on-screen order followed by a proper prefix
    of at least CUT_MIN characters of the label that comes next; and no forbidden word in that prefix. An unknown
    piece, a label out of order, a cut anywhere but at the end or a box reaching outside the band: False (the line
    counts whole, as before)."""
    x, y, w, h = actions.LABEL_ROW
    if len(box) != 4 or not (x <= box[0] and y <= box[1] and box[0] + box[2] <= x + w and box[1] + box[3] <= y + h):
        return False
    labels = [label for label, _x in actions.HUD_LABEL_ROW]
    line = re.sub(r"\s", "", text)
    for start in range(len(labels)):
        rest, index = line, start
        while index < len(labels) and rest.startswith(labels[index]):
            rest, index = rest[len(labels[index]):], index + 1
        if index == start or index == len(labels):
            continue
        nxt = labels[index]
        # ``rest`` never starts with ``nxt`` (the loop took it), so a prefix of it is a proper one.
        if len(rest) >= CUT_MIN and nxt.startswith(rest) and not re.search(FORBIDDEN_WORDS, rest):
            return True
    return False


CUT_MIN = 2  # risk 716: the shortest cut label piece that may end a label row (cut_label_row)
WORD_EDGE = 6  # a word read in a window counts only when its box stays this far inside the window (not clipped)


def locate_word(recognize, line_text: str, line_box, start: int, word: str):
    """The box of ``word`` (at character ``start`` of an OCR line of HUD labels) read on its own by OCR in windows
    of the line, or None when no window reads it whole. A window counts only when it reads exactly the word and the
    word's box stays WORD_EDGE inside the window's right side (and its left side, for a word inside the line), so a
    glyph cut by the window cannot make the word look shorter than it is. A word at the start of the line keeps the
    line's left edge."""
    x, y, w, h = [int(v) for v in line_box]
    glyph = max(1, h)
    estimate = round(x + w * start / max(1, len(line_text)))
    lefts = (x - 4, x) if start == 0 else (estimate - glyph, estimate - WORD_EDGE - 4)
    for left in (max(0, value) for value in lefts):
        for width in range(round(glyph * (len(word) + .5)), round(glyph * (len(word) + 2.5)) + 1, 4):
            result = recognize(FORBIDDEN, {"roi": [left, max(0, y - 4), width, h + 8], "expected": ".+"})
            if result is None or not getattr(result, "hit", False):
                continue
            for row in _rows(result):
                found = [int(v) for v in getattr(row, "box", None) or []]
                if str(getattr(row, "text", "") or "").strip() != word or len(found) != 4:
                    continue
                if found[0] + found[2] > left + width - WORD_EDGE:
                    continue  # touches the window's right side: maybe cut
                if start == 0:
                    right = found[0] + found[2]
                    return [min(found[0], x), found[1], right - min(found[0], x), found[3]]
                if found[0] >= left + WORD_EDGE:
                    return found
    return None


def forbidden_word_near(recognize, target, extra: str | None = None) -> str | None:
    """A forbidden word within FORBIDDEN_MARGIN of ``target`` (a point or a box), for the named HUD actions, where
    the shortcut labels sit close together and 共鸣 (the gacha) is one of them. Every line read on the full frame
    counts with its full OCR box, except a line of HUD labels within the margin: each forbidden word in it must then
    be read on its own (locate_word) and clear the margin, and a word that cannot be read on its own refuses.
    ``extra``: a regular expression of a task's own danger words, read in the same OCR (FORBIDDEN's expected widened
    to both lists), so it costs no second recognition on a confirming frame."""
    pattern = FORBIDDEN_WORDS if extra is None else f"{FORBIDDEN_WORDS}|{extra}"
    result = recognize(FORBIDDEN) if extra is None else recognize(FORBIDDEN, {"expected": pattern})
    if result is None:
        return "检查不了要点的地方附近有没有危险按钮"
    if not getattr(result, "hit", False):
        return None
    box = [int(v) for v in target] if len(target) == 4 else [int(target[0]), int(target[1]), 1, 1]
    for row in _rows(result):
        found, text = getattr(row, "box", None), str(getattr(row, "text", "") or "")
        if found is None or len(found) != 4 or not _within_margin([int(v) for v in found], box):
            continue
        if not hud_label_row(text, [int(v) for v in found]):
            return text or "危险按钮"
        for match in re.finditer(pattern, text):
            word = locate_word(recognize, text, found, match.start(), match.group(0))
            if word is None or _within_margin(word, box):
                return match.group(0)
    return None


def _forbidden_near(recognize, box, allowed=None) -> str | None:
    """A forbidden label whose box comes within FORBIDDEN_MARGIN of ``box``, read whole on the full frame (a region
    cropped around the point could cut 删除 off a label that ends just inside the margin). ``allowed(text, row_box)``,
    when given, names the one row that is not taken as a danger (resonance_shop_row's exception); every other row
    counts as before."""
    result = recognize(FORBIDDEN)
    if result is None:
        return "检查不了要点的地方附近有没有危险按钮"
    if not getattr(result, "hit", False):
        return None
    for row in _rows(result):
        found = [int(v) for v in getattr(row, "box", None) or []]
        if not _within_margin(found, box):
            continue
        text = str(getattr(row, "text", "") or "")
        if allowed is not None and len(found) == 4 and allowed(text, found):
            continue
        return text or "危险按钮"
    return None


# The orchestrator's narrow exception to the 共鸣 danger word (2026-12-10, the monthly exchange, page track lead 52):
# 共鸣 stays a forbidden word everywhere (the gacha) except one row: the 商城 page's left-column label 「共鸣商店」, the way
# to 静谧水滴兑换. A forbidden row is that exception only when the frame's page is titled exactly 商城, the row reads
# exactly 共鸣商店 (whitespace aside: nothing merged into it), its whole box lies in the left column (x 0 to
# RESONANCE_SHOP_RIGHT) and it is the tapped label itself (its box within actions.CONFIRM_TOLERANCE of the target's).
RESONANCE_SHOP_LABEL, RESONANCE_SHOP_TITLE, RESONANCE_SHOP_RIGHT = "共鸣商店", "商城", 130


# The orchestrator's second narrow exception (2026-12-10): the 共鸣水晶 card on 静谧水滴兑换. A forbidden row is that
# exception only when the frame's page is titled exactly 商城, the row reads exactly 共鸣水晶, its whole box lies in the
# card area (x CRYSTAL_CARD_X), and it is the tapped name itself. That 共鸣商店 is selected in the left column and
# 静谧水滴兑换 positively selected on the same frame is the caller's accept (android.exchange.quiet_state), checked on
# both tap frames before this allowance can matter.
CRYSTAL_CARD_LABEL, CRYSTAL_CARD_X = "共鸣水晶", (300, 1160)


def crystal_card_row(screen, text, row_box, target) -> bool:
    """Whether the forbidden row ``text`` at ``row_box`` is the 共鸣水晶 card exception on this frame (see above)."""
    if not is_exactly(screen, RESONANCE_SHOP_TITLE) or _squash(text) != CRYSTAL_CARD_LABEL:
        return False
    if row_box is None or len(row_box) != 4 or target is None or len(target) != 4:
        return False
    x, _y, w, _h = row_box
    if x < CRYSTAL_CARD_X[0] or x + w > CRYSTAL_CARD_X[1]:
        return False
    return actions._near(list(row_box), list(target))


# Risk 717 (the orchestrator 12-11, 素材激化): 「前往」 is tapped in one place only, the realm page titled exactly
# 素材激化幻境 (upstream MaaNikki_Jihua_Go), the button read alone exactly 前往 at its place under 奖励预览 (survey
# 2026-12-11 17:34, two frames: [868,647,69,37]), within JIHUA_GO_SLACK px of JIHUA_GO_BOX and its size within
# JIHUA_GO_SIZE_SLACK. 立即前往 and every other 前往 stay untouched (the realm danger words keep refusing them).
JIHUA_GO_TITLE, JIHUA_GO_LABEL = "素材激化幻境", "前往"
JIHUA_GO_BOX = (868, 647, 69, 37)
JIHUA_GO_SLACK, JIHUA_GO_SIZE_SLACK = 16, 12


def jihua_go_row(screen, text, row_box) -> bool:
    """Whether ``text`` at ``row_box`` is the 素材激化幻境 page's 「前往」 (risk 717, see above) on this frame."""
    if not is_exactly(screen, JIHUA_GO_TITLE) or _squash(text or "") != JIHUA_GO_LABEL:
        return False
    if row_box is None or len(row_box) != 4:
        return False
    x, y, w, h = row_box
    bx, by, bw, bh = JIHUA_GO_BOX
    return (abs(x - bx) <= JIHUA_GO_SLACK and abs(y - by) <= JIHUA_GO_SLACK
            and abs(w - bw) <= JIHUA_GO_SIZE_SLACK and abs(h - bh) <= JIHUA_GO_SIZE_SLACK)


def resonance_shop_row(screen, text, row_box, target) -> bool:
    """Whether the forbidden row ``text`` at ``row_box`` is the 共鸣商店 exception on this frame (see above)."""
    if not is_exactly(screen, RESONANCE_SHOP_TITLE) or _squash(text) != RESONANCE_SHOP_LABEL:
        return False
    if row_box is None or len(row_box) != 4 or target is None or len(target) != 4:
        return False
    x, _y, w, _h = row_box
    if x < 0 or x + w > RESONANCE_SHOP_RIGHT:
        return False
    return actions._near(list(row_box), list(target))


def _shop_back_clear(node, screen, frame, recognize) -> bool:
    """For a back-arrow tap: on a frame whose own title (as read on that frame, not the title the caller asked for,
    e.g. 「美鸭梨商城」 still starts with 美鸭梨) is 商城-like, shop_arrow_clear (GuardRefusal on a price band over the
    arrow); True for any other tap or page (Codex refit review rounds 1 and 2, finding 4)."""
    if node != actions.BACK_ARROW or screen is None or not shop_like(screen.title):
        return True
    return shop_arrow_clear(frame, recognize)


def tap_on_page(rt, title: str, node: str, *, override=None, delay: float = .5, verify=None, accept=None,
                retry: bool = True, exact: bool = False, kind: str = "page", place: str | None = None,
                aim=None, allowed_row=None, band=None, quiet: float = 0) -> bool:
    """Tap ``node`` on the page titled ``title`` (decided and confirmed on fresh frames; ``kind="modal"``: on the
    recognised modal named ``title`` instead, e.g. 兑换奖励, with the same rules). ``verify(frame)`` and
    ``accept(frame, recognize)``, when given, must hold on both of them too (e.g. a button that is enabled, the whole
    expected state of the page). False when the run stopped; GuardRefusal when the point is next to a forbidden word.

    The deciding frame must be that page with the target (and ``verify``/``accept``): any other frame raises
    FrameMismatch with it, nothing sent. A confirming frame that shows another screen (another page or title, the
    quit dialog, a popup, anything recognised) raises FrameMismatch with it too and is never decided past. With
    ``retry``, a confirming frame on which nothing is recognised yet (a transition), or the same page with its target
    moved or its state not yet right, means deciding again; without it those raise FrameMismatch as well. Only a
    frame voided by a focus change is always decided again. ``exact``: the page's whole title must be ``title``
    (whitespace aside) on both frames, not only start with it (美鸭梨 and 美鸭梨挖掘; a page observed on screen and
    left by its own title). ``place``: how messages name the page (e.g. a page observed on screen, whose OCR'd title
    is not for the user). A back arrow on a frame whose own title is 商城-like also needs the shop's price check
    (_shop_back_clear), after ``verify``/``accept``. ``aim(frame, recognize, box)``, when given, is the point inside
    the target's box the tap goes to (None: no such point, as a target in the wrong state), found on each tap frame:
    the two must lie within actions.CONFIRM_TOLERANCE of each other, no forbidden label may come within
    FORBIDDEN_MARGIN of either point (besides the check around the box), and the tap goes to the confirming frame's
    (by default the box's middle pixel). ``allowed_row(screen, text, row_box, target)``, when given (only
    resonance_shop_row), lets that one forbidden row through the check around the target's box on each tap frame
    (not around an aimed point); it is never given with ``aim``. Risk 735, only the shutter: ``band`` (seconds,
    still_valid), after every check of the confirming frame, waits that long after the latest dispatch and opens the
    ``quiet`` window in the same locked step (keep_gap; the deadline unchanged); if it slept, still_valid() (no frame)
    must hold as accept must. ``quiet`` is opened again right before the Click and right after it returns."""
    from android.gesture import DecisionExpired
    from android.session import ForegroundChanged
    place = place or f"「{title_name(title)}」{SCREEN_WORDS[kind]}"
    last, expiries = None, Expiries(actions.CONFIRM_DEADLINE_S)
    for _attempt in range(rt.TOUCH_KEY_ATTEMPTS):
        screen, decided, recognize = screen_now(rt)
        if decided is None:
            return False
        try:
            target = _target(screen, recognize, title, node, override, exact, kind, place)
        except PageMismatch as error:
            raise FrameMismatch(str(error), screen, decided, recognize) from None
        if allowed_row is not None and aim is not None:
            raise ValueError("allowed_row goes without aim")
        word = _forbidden_near(recognize, target, None if allowed_row is None else
                               (lambda text, box, screen=screen, target=target: allowed_row(screen, text, box, target)))
        if word:
            raise GuardRefusal(GUARD_TAP, decided, word)
        aimed = aim(decided, recognize, target) if aim is not None else None
        # the forbidden-label check around the point the tap goes to (Codex p8-unit7-r1, 1)
        if aimed is not None and (word := _forbidden_near(recognize, _point_box(aimed))):
            raise GuardRefusal(GUARD_TAP, decided, word)
        if (verify is not None and not verify(decided)) or (accept is not None and not accept(decided, recognize)) \
                or not _shop_back_clear(node, screen, decided, recognize) or (aim is not None and aimed is None):
            raise FrameMismatch(f"{place}上要点的东西状态不对", screen, decided, recognize)
        if not rt._frame_still_valid(decided):
            continue
        fresh, confirming, recognize_b = screen_now(rt)
        if confirming is None:
            return False
        not_after = decision_deadline(confirming, actions.CONFIRM_DEADLINE_S)  # from its screencap's dispatch
        if not rt._frame_still_valid(confirming):
            continue
        last = fresh, confirming, recognize_b
        if not (_on_screen(fresh, title, exact, kind) and same_title(fresh.title, screen.title)):
            if retry and nothing_recognised(fresh, recognize_b):
                continue
            raise FrameMismatch(f"确认时画面已经不是{place}", fresh, confirming, recognize_b)
        result = recognize_b(node, override) if override else recognize_b(node)
        confirmed = actions._box(result) if actions._hit(result) else None
        if confirmed is None or not actions._near(confirmed, target):
            if retry:
                continue
            raise FrameMismatch(f"确认时{place}上要点的东西不在原处", fresh, confirming, recognize_b)
        word = _forbidden_near(recognize_b, confirmed, None if allowed_row is None else (
            lambda text, box, fresh=fresh, confirmed=confirmed: allowed_row(fresh, text, box, confirmed)))
        if word:
            raise GuardRefusal(GUARD_TAP, confirming, word)
        point = aim(confirming, recognize_b, confirmed) if aim is not None else None
        if point is not None and (word := _forbidden_near(recognize_b, _point_box(point))):
            raise GuardRefusal(GUARD_TAP, confirming, word)
        if (verify is not None and not verify(confirming)) or \
                (accept is not None and not accept(confirming, recognize_b)) or \
                not _shop_back_clear(node, fresh, confirming, recognize_b) or \
                (aim is not None and (point is None or not actions._near(point, aimed))) or \
                (band is not None and device_input().keep_gap(band[0], quiet) and not band[1]()):  # risk 735, last
            if retry:
                continue
            raise FrameMismatch(f"确认时{place}上要点的东西状态不对", fresh, confirming, recognize_b)
        if not (rt._frame_still_valid(decided) and rt._frame_still_valid(confirming)):
            continue
        try:
            device_input().begin_quiet(quiet)  # risk 735 (0: changes nothing); then the unchanged send and deadline
            if not rt.action("Click", target=confirmed if aim is None else _point_box(point), source_frame=confirming,
                             _not_after=not_after):
                return False
        except (ForegroundChanged, DecisionExpired) as error:
            expiries.note(error, confirming)
            continue
        return device_input().begin_quiet(quiet) or rt.pause(delay)  # risk 735: the window counted after the lift
    reason = f"在{place}上" + expiries.text(rt.TOUCH_KEY_ATTEMPTS, f"连续 {rt.TOUCH_KEY_ATTEMPTS} 次没能在稳定的画面上确认要点的位置")
    if last is not None:
        raise FrameMismatch(reason, *last)
    raise PageMismatch(reason)


class Expiries:
    """The attempts of a two-frame tap or swipe that were cancelled at the dispatch's last check because the confirming
    frame had outlived ``limit`` (DecisionExpired; a frame that predates an input, FramePredatesInput, is a voided
    frame, not an expiry), with each confirming frame's age then, for the stop message after the last attempt: when
    every attempt expired, the message says so with the measured age instead of "焦点在变" (risk 369)."""

    def __init__(self, limit: float):
        self.limit, self.ages = limit, []

    def note(self, error, frame):
        from android.gesture import DecisionExpired
        from android.runtime import FramePredatesInput
        if not isinstance(error, DecisionExpired) or isinstance(error, FramePredatesInput):
            return
        age = getattr(error, "age", None)  # Runtime._dispatch_touch: at its last check, from the frame's dispatch
        self.ages.append(time.monotonic() - frame_dispatched(frame) if age is None else age)

    def text(self, attempts: int, default: str) -> str:
        """``default`` (the helper's message for frames that were voided or never settled) when no attempt expired;
        otherwise what happened, with the slowest confirming frame against the limit, never the default's wording."""
        if not self.ages:
            return default
        late = (f"决定之后来不及发出：确认那张截图到发送前最后一次检查用了 {max(self.ages):.2f} 秒，"
                f"超过了 {self.limit:g} 秒的期限")
        if len(self.ages) >= attempts:
            return f"连续 {attempts} 次{late}，什么都没有发出去"
        # Mixed: the other attempts' frames were voided (a focus change, an input since, an unsettled frame), so the
        # helper's default wording (which may say 焦点在变) is not used (Codex p8-clock-r1, finding 4).
        return (f"连续 {attempts} 次没能发出：{len(self.ages)} 次是{late}，另外 {attempts - len(self.ages)} 次依据的"
                f"截图失效了（焦点变过、之后有过输入或画面没稳定），什么都没有发出去")


def _point_box(point):
    return [int(point[0]), int(point[1]), 1, 1]


class SwipeMismatch(FrameMismatch):
    """A tap frame of swipe_on_page is not the expected state: that frame goes to the caller, to be saved; nothing
    was sent and the swipe is not decided again."""


def once_per_frame(recognize):
    """``recognize`` on one frame with each (node, override) run once: a repeated call gets the first call's result
    (None included), so the checks of one swipe frame share their recognitions (the forbidden-word OCR for both
    points, a node a caller's ``accept`` reads twice) instead of running them again. The frame and the nodes are the
    same, so every check still sees what it saw before."""
    seen = {}

    def recognize_once(node, override=None):
        key = (node, json.dumps(override, sort_keys=True, ensure_ascii=False, default=repr) if override else None)
        if key not in seen:
            seen[key] = recognize(node, override) if override else recognize(node)
        return seen[key]
    return recognize_once


def swipe_on_page(rt, title: str, begin, end, *, duration: int, accept, delay: float = .5, exact: bool = False,
                  deadline: float | None = None) -> bool:
    """One swipe from the point ``begin`` to the point ``end`` on the page titled ``title``, with the rules of
    tap_on_page: decided on a fresh focus-confirmed frame that is that page and that ``accept(frame, recognize)``
    takes (the caller's whole expected state, e.g. the list it read, no price band near either point), neither point
    within FORBIDDEN_MARGIN of a forbidden label; confirmed on a fresh frame (same title, ``accept``, guard); both
    frames still valid; sent as a Swipe carrying the confirming frame, through the same reserved, logged and
    device-confirmed path as a tap (the device must show this gesture's own lift afterwards). False when the run
    stopped; SwipeMismatch (nothing sent, no second attempt) with the first tap frame that is not the expected state;
    GuardRefusal next to a forbidden word. Only a frame voided by a focus change is decided again. ``exact``: the
    page's whole title must be ``title`` (whitespace aside) on both frames, as in tap_on_page.

    On each frame every check runs as before (the whole screen read, the guard at both points, ``accept``), but each
    recognition at most once (once_per_frame: the guard's OCR serves both points, ``accept`` reuses what was already
    read on that frame). The confirming frame's decision stays valid for ``deadline`` seconds from its screencap's
    dispatch (android.device.decision_deadline), by default a tap's
    actions.CONFIRM_DEADLINE_S; only a caller whose ``accept`` checks the start point's own pixels on both frames
    (blank list background, a dark column gap: the weekly gifts' swipes) passes actions.SWIPE_CONFIRM_DEADLINE_S. The
    runner's performance JSON records the confirming side (from that capture's request to the dispatch call, for
    attempts that reach it) as "confirm.swipe"."""
    from android.gesture import DecisionExpired
    from android.runtime import record
    from android.session import ForegroundChanged
    points = (_point_box(begin), _point_box(end))
    expiries = Expiries(actions.CONFIRM_DEADLINE_S if deadline is None else deadline)
    for _attempt in range(rt.TOUCH_KEY_ATTEMPTS):
        screen, decided, recognize = screen_now(rt)
        if decided is None:
            return False
        if not rt._frame_still_valid(decided):
            continue
        recognize = once_per_frame(recognize)
        if not _on_screen(screen, title, exact):
            raise SwipeMismatch(f"要滑动时画面不是「{title}」页面", screen, decided, recognize)
        for box in points:
            word = _forbidden_near(recognize, box)
            if word:
                raise GuardRefusal(GUARD_SWIPE, decided, word)
        if not accept(decided, recognize):
            raise SwipeMismatch(f"「{title}」页面的状态不对，没有滑动", screen, decided, recognize)
        started = time.perf_counter()  # the confirming side: recorded below only for an attempt that is sent
        fresh, confirming, recognize_b = screen_now(rt)
        if confirming is None:
            return False
        not_after = decision_deadline(confirming, actions.CONFIRM_DEADLINE_S if deadline is None else deadline)
        if not (rt._frame_still_valid(decided) and rt._frame_still_valid(confirming)):
            continue
        recognize_b = once_per_frame(recognize_b)
        if not _on_screen(fresh, title, exact) or not same_title(fresh.title, screen.title):
            raise SwipeMismatch(f"确认滑动时画面已经不是「{title}」页面", fresh, confirming, recognize_b)
        for box in points:
            word = _forbidden_near(recognize_b, box)
            if word:
                raise GuardRefusal(GUARD_SWIPE, confirming, word)
        if not accept(confirming, recognize_b):
            raise SwipeMismatch(f"确认滑动时「{title}」页面的状态变了，没有滑动", fresh, confirming, recognize_b)
        if not (rt._frame_still_valid(decided) and rt._frame_still_valid(confirming)):
            continue
        confirmed = time.perf_counter() - started  # recorded after the dispatch call, as confirm.shortcut
        try:
            if not rt.action("Swipe", begin=points[0][:2], end=points[1][:2], duration=int(duration),
                             source_frame=confirming, _not_after=not_after):
                return False
        except (ForegroundChanged, DecisionExpired) as error:
            expiries.note(error, confirming)
            continue
        finally:
            record("confirm.swipe", confirmed)
        return rt.pause(delay)
    raise PageMismatch(f"在「{title}」页面上滑动：" + expiries.text(
        rt.TOUCH_KEY_ATTEMPTS, f"连续 {rt.TOUCH_KEY_ATTEMPTS} 次没能在稳定的画面上确认要滑动的位置（焦点在变）"))


SETTLE_STEP = .4  # seconds between two fresh tap frames while a target is not settled yet (until_settled)
SETTLE_LOOK = 3.0  # seconds the shared steps below read again a frame whose HUD row or page title OCR did not read


def unread_title(screen) -> bool:
    """A lit back arrow (no dimming, no popup recognised) whose page title OCR did not read on this frame."""
    return screen is not None and screen.kind == "unknown" and screen.reason == actions.TITLE_UNREAD


def unread_hud(screen) -> bool:
    """The lit HUD duck (no dimming, no popup recognised) with the shortcut row's text not read on this frame."""
    return screen is not None and screen.kind == "unknown" and screen.reason == actions.HUD_TEXT_UNREAD


def half_read(screen) -> bool:
    """unread_title or unread_hud: a page or the HUD whose text flickered, not settled yet; never tapped on. A title
    that reads as another one is not this (it cannot be told from another page)."""
    return unread_title(screen) or unread_hud(screen)


def until_settled(rt, attempt, unsettled, seconds: float, step: float = SETTLE_STEP):
    """``attempt()`` (a single-attempt tap or swipe: tap_on_page or tap_on_layer with retry=False, swipe_on_page) again
    on fresh frames while the frame it refused on is not settled yet: a FrameMismatch (nothing was sent) whose frame
    ``unsettled(screen, frame, recognize)`` takes, typically the same page in the same state with the target, or the
    state the tap needs, not read on that frame (OCR flicker beside a moving scene particle: the whole-preset client
    run 5 of 2026-12-07 read the 兑换码 row's 使用 as 「使用.」 on its tap frame). Until ``seconds`` after the first
    attempt; then that FrameMismatch is raised as before, and so is one whose frame ``unsettled`` does not take
    (another page, a popup, the target's page with something else wrong). A guard refusal, the 「重复登录提醒」 or
    anything else ``attempt`` raises propagates at once. Every attempt keeps its own rules: both tap frames must show
    the target (and its accept/verify) or nothing is sent. Returns what ``attempt`` returns; False when the run
    stopped while waiting."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            return attempt()
        except GuardRefusal:
            raise
        except FrameMismatch as error:
            if time.monotonic() >= deadline or error.screen is None or error.frame is None \
                    or not unsettled(error.screen, error.frame, error.recognize):
                raise
            # The performance log: how often a tap or swipe was decided again, and on what (the refusal's fixed
            # message: a place and a node name, never OCR'd text).
            from performance import count
            count("settle.retry")
            count(f"settle.retry:{error}")
        if getattr(rt, "stopped", False) or not rt.pause(step):
            return False


LEAVE_PAGE_WAIT = 5  # seconds a page may stay on screen after its back arrow was tapped (single-attempt to_hud)


LEAVING = "要离开的页面"  # how messages name a page observed on screen (its OCR'd title is not for the user)


def shop_like(title: str) -> bool:
    """A page title that is or may be 商城 (OCR misreads such as 商域 or 「·商城」 included): its back arrow lies near
    the shop's price bands."""
    return "商" in _squash(title)


def shop_arrow_clear(frame, recognize) -> bool:
    """For a back arrow on a 商城-like page (shop_like), on each tap frame: shop.arrow_clear, the weekly task's price
    check (the arrow's whole box clear of every price band; False when the arrow is not found), whichever task taps it
    (Codex refit review round 1, finding 4: a task started after the weekly gifts stopped on 商城 tapped that arrow
    without it). A price band over the arrow, or a price check that could not run, refuses as GuardRefusal with that
    frame (no tap, no navigation afterwards)."""
    from android import shop
    try:
        return shop.arrow_clear(frame, recognize)
    except shop.Stop as error:
        raise GuardRefusal(str(error), frame) from None




def to_hud(rt, attempts: int = 4, *, rejected=None, single: bool = False, accept=None, first=None) -> bool:
    """Back to the open-world HUD before a task: the back arrow of the page that is showing, tapped through
    tap_on_page on that page left by its whole observed title (``exact``: whitespace aside, both tap frames, with the
    forbidden-label check). A modal, the quit dialog, an unrecognised screen or a tap frame that is not that page
    (FrameMismatch, nothing sent) stops the task; ``rejected(frame, reason)``, when given, receives the frame it
    stopped on (the refusing tap frame when there is one). A guard refusal propagates. Reasons never quote an OCR'd
    title.

    ``single``: each back arrow is one attempt (tap_on_page with retry=False: a tap frame that is not that page in
    the same state stops, with that frame), and no other back arrow is decided until fresh frames show that page
    gone (left_page): the HUD (done, also after the last allowed back arrow) or a page with another title. That page
    staying up for LEAVE_PAGE_WAIT, or anything else positively recognised meanwhile (the quit dialog, a modal such
    as 兑换奖励, an unknown popup), stops with that frame instead of being tapped again.

    ``accept(title, frame, recognize)``, when given, must hold on both tap frames of each back arrow too (the page's
    observed title), as tap_on_page's ``accept``; it may also raise its own stop, which propagates with nothing sent
    (e.g. the 商城 back arrow inside a price zone, shop.recovery_arrow_clear). Without it the tap is as before (a
    商城-like page's arrow still needs tap_on_page's own price check).

    ``first``: the caller's own fresh ``(screen, frame, recognize)`` of the start, judged here as the first look
    instead of a new capture (a refusal seen only on that frame still refuses, with that frame)."""
    for _ in range(attempts):
        screen, frame, recognize = first if first is not None else screen_now(rt)
        first = None
        settle_until = time.monotonic() + SETTLE_LOOK
        while frame is not None:  # a look whose HUD row or page title is not read yet, or a transition: read again
            refuse_duplicate_login(screen, frame)  # the caller's own first look too
            if not (rt._frame_still_valid(frame) and (half_read(screen) or nothing_recognised(screen, recognize))
                    and time.monotonic() < settle_until):
                break
            from performance import count
            count("settle.look:to_hud")
            if not rt.pause(SETTLE_STEP):
                return False
            screen, frame, recognize = screen_now(rt)
        if frame is None:
            return False
        if not rt._frame_still_valid(frame):
            reason = "焦点变了，这张截图作废"
        elif screen.kind == "hud":
            return True
        elif screen.kind == "page":
            title = screen.title
            try:
                extra = {} if accept is None else {
                    "accept": lambda frame, recognize, title=title: accept(title, frame, recognize)}
                # A tap frame of that page whose title is not read yet: read again (a misread title still stops).
                if not until_settled(rt, lambda title=title, extra=extra: tap_on_page(
                        rt, title, actions.BACK_ARROW, retry=not single, exact=True, place=LEAVING, **extra),
                        lambda s, f, r: unread_title(s), SETTLE_LOOK):
                    return False
            except GuardRefusal:
                raise
            except PageMismatch as error:  # nothing sent
                frame, reason = (error.frame if error.frame is not None else frame), str(error)
            else:
                if not single:
                    continue
                state, frame, after = left_page(rt, title)
                if state is None:
                    return False
                if state == "left":
                    if after.kind == "hud":
                        return True
                    continue
                reason = ("点了返回箭头之后，页面一直没有离开" if state == "timeout" else
                          f"点了返回箭头之后出现了{after.reason or SCREEN_KINDS.get(after.kind, after.kind)}")
        else:
            reason = screen.reason or f"当前画面是{SCREEN_KINDS.get(screen.kind, screen.kind)}"
        if rejected is not None:
            rejected(frame, reason)
        return False
    return False


SCREEN_KINDS = {"hud": "大世界", "page": "另一个页面", "modal": "弹窗", "quit_dialog": "退出确认框", "unknown": "认不出的画面",
                actions.DUPLICATE_LOGIN_KIND: "重复登录提醒"}


def left_page(rt, title: str, seconds: float | None = None, step: float = .3):
    """After a back arrow on the page titled exactly ``title``: ``("left", frame, screen)`` once a fresh valid frame
    shows the HUD or a page with another title (whitespace aside: OCR spacing alone is the same page); ``("other",
    frame, screen)`` on the first one that shows anything else recognised (the quit dialog, a modal, an unknown
    screen with a close mark, duck or back arrow: not proof that the page went); ``("timeout", frame, screen)`` when the time runs out first (the last valid frame); frames
    of that page, frames on which nothing at all is recognised yet and frames whose HUD row or page title is not read
    (half_read: neither proof of leaving nor of anything else) are waited through. ``(None, None, None)``
    when the run stopped."""
    import time
    seconds = LEAVE_PAGE_WAIT if seconds is None else seconds
    deadline, last = time.monotonic() + seconds, (None, None)
    while not rt.stopped:
        screen, frame, recognize = screen_now(rt)
        if frame is None:
            return None, None, None
        if rt._frame_still_valid(frame):
            last = frame, screen
            if screen.kind == "hud" or (screen.kind == "page" and not title_is(screen.title, title)):
                return "left", frame, screen
            if not (screen.kind == "page" or half_read(screen) or nothing_recognised(screen, recognize)):
                return "other", frame, screen
        if time.monotonic() >= deadline:
            return ("timeout", *last) if last[0] is not None else ("timeout", frame, screen)
        rt.pause(step)
    return None, None, None


def tap_shortcut(rt, action: str, *, delay: float = .35, words: str | None = None) -> bool:
    """_tap_shortcut_once, decided again on fresh frames for SETTLE_LOOK while the tap frame it refused on is the HUD
    (or the lit HUD with its row unread: unread_hud) with the shortcut not found in place on it (OCR flicker of the
    row, a particle in the icon box); a tap frame that is anything else (a page, the quit dialog, a popup's close
    mark, a top banner) still stops at once."""
    return until_settled(rt, lambda: _tap_shortcut_once(rt, action, delay=delay, words=words),
                         lambda s, f, r: s.kind == "hud" or unread_hud(s), SETTLE_LOOK)


def _tap_shortcut_once(rt, action: str, *, delay: float = .35, words: str | None = None) -> bool:
    """One tap on the HUD shortcut ``action`` (actions.HUD_SHORTCUTS), only from the HUD: decided on a fresh frame
    that is the HUD with the shortcut found (actions.read_screen, actions.plan_tap), confirmed on a fresh frame by
    what the tap needs (actions.confirm_shortcut: no quit dialog or modal close mark, no top banner, the shortcut
    exposed in place; that frame is not classified again, so the confirming side fits CONFIRM_DEADLINE_S), no
    forbidden word near the point on either (forbidden_word_near, as the named actions), and sent with the
    confirming frame. Unlike the named action (Runtime.key), it never cancels a quit dialog and never decides again
    on a frame that disagrees: a deciding frame that is not the HUD with the shortcut in place, or a confirming frame
    that does not confirm it, raises FrameMismatch with that frame (nothing sent; for the confirming frame without a
    screen read). False when the run stopped; GuardRefusal next to a forbidden word. Only a frame voided by a focus
    change is decided again. ``words``: a task's own danger words (a regular expression), checked with the shared
    ones on both frames in the same OCR (forbidden_word_near's ``extra``)."""
    from android.gesture import DecisionExpired
    from android.runtime import record
    from android.session import ForegroundChanged
    name = actions.ACTION_NAMES[action]
    if action not in actions.HUD_SHORTCUTS:
        raise ValueError(action)
    expiries = Expiries(actions.CONFIRM_DEADLINE_S)
    for _attempt in range(rt.TOUCH_KEY_ATTEMPTS):
        screen, decided, recognize = screen_now(rt)
        if decided is None:
            return False
        if not rt._frame_still_valid(decided):
            continue
        if screen is None or screen.kind != "hud":
            raise FrameMismatch(f"要点「{name}」快捷入口时画面不是大世界", screen, decided, recognize)
        try:
            plan = actions.plan_tap(action, screen, recognize)
        except actions.ScreenUnrecognised as error:
            raise FrameMismatch(str(error), screen, decided, recognize) from error
        word = forbidden_word_near(recognize, plan.target, words)
        if word:
            raise GuardRefusal(f"「{name}」快捷入口旁边有危险按钮，没有点，任务停止", decided, word)
        started = time.perf_counter()  # the confirming side: recorded below only for an attempt that is sent
        confirming = rt._fresh_device_frame()
        if confirming is None:
            return False
        # from its screencap's dispatch; checked by Runtime._dispatch_touch
        not_after = decision_deadline(confirming, actions.CONFIRM_DEADLINE_S)
        if not (rt._frame_still_valid(decided) and rt._frame_still_valid(confirming)):
            continue
        recognize_b = rt._recognizer_on(confirming)
        target, reason = actions.confirm_shortcut(plan, recognize_b)
        if target is None:
            if reason in (actions.DUPLICATE_LOGIN_STOP, actions.DUPLICATE_UNCHECKED_STOP):  # header read or unread
                raise DuplicateLogin(confirming, reason)
            # The confirming frame classified only now (nothing is sent after a refusal, so the deadline no longer
            # matters): tap_shortcut reads the HUD again when the shortcut flickered, and stops on anything else.
            raise FrameMismatch(f"确认时{reason}", actions.read_screen(recognize_b), confirming, recognize_b)
        word = forbidden_word_near(recognize_b, target, words)
        if word:
            raise GuardRefusal(f"「{name}」快捷入口旁边有危险按钮，没有点，任务停止", confirming, word)
        if not (rt._frame_still_valid(decided) and rt._frame_still_valid(confirming)):
            continue
        # The runner's performance JSON: from the confirming capture's request to the dispatch call, recorded after
        # that call so the recording cannot use up the confirmation's time.
        confirmed = time.perf_counter() - started
        try:
            if not rt.action("Click", target=target, source_frame=confirming, _not_after=not_after):
                return False
        except (ForegroundChanged, DecisionExpired) as error:
            expiries.note(error, confirming)
            continue
        finally:
            record("confirm.shortcut", confirmed)
        return rt.pause(delay)
    raise PageMismatch(f"点「{name}」快捷入口：" + expiries.text(
        rt.TOUCH_KEY_ATTEMPTS, f"连续 {rt.TOUCH_KEY_ATTEMPTS} 次没能在稳定的画面上确认「{name}」快捷入口（焦点在变）"))


def tap_duck(rt, *, words=None, check=None) -> bool:
    """_tap_duck_once, decided again on fresh frames for SETTLE_LOOK while the frame it refused on is the HUD (or the
    lit HUD with its row unread) on which ``check`` holds: the duck not yet found exposed in place, e.g. a particle
    over it. Any other screen, or a failed ``check``, still stops at once."""
    return until_settled(rt, lambda: _tap_duck_once(rt, words=words, check=check),
                         lambda s, f, r: (s.kind == "hud" or unread_hud(s)) and (check is None or bool(check(s, r))),
                         SETTLE_LOOK)


def _tap_duck_once(rt, *, words=None, check=None) -> bool:
    """The 美鸭梨 menu from the HUD by one strict tap on the duck (tap_on_layer: the HUD with the duck exposed
    (actions.duck_exposed) on both tap frames and its tap point, on its verified artwork, in the same place; no
    forbidden label within FORBIDDEN_MARGIN of the whole duck on either, read as the named action reads it,
    forbidden_word_near). Unlike the shared named action (Runtime.key("menu"), which
    cancels a quit dialog and decides again, architecture decision 2), a quit dialog or any other screen on any
    frame stops with that frame (FrameMismatch); there is no second attempt. False when the run stopped.
    ``words(recognize, box)``, when given, is a task's own danger-word check, run around the whole duck on both
    frames after the shared one; the label it returns refuses the tap (GuardRefusal) as a forbidden one does.
    ``check(screen, recognize)``, when given, must also hold on the first look and on both tap frames (else
    LayerMismatch with that frame)."""
    screen, frame, recognize = screen_now(rt)
    if frame is None:
        return False
    if screen is None or screen.kind != "hud":
        raise FrameMismatch("要打开美鸭梨菜单时画面不是大世界", screen, frame, recognize)
    point, reason = actions.duck_exposed(recognize, screen.targets["duck"])
    if point is None:
        raise FrameMismatch(reason, screen, frame, recognize)
    if check is not None and not check(screen, recognize):  # the first look too, not only the two tap frames
        raise LayerMismatch("要打开美鸭梨菜单时大世界上有不该有的东西", screen, frame, recognize)

    def locate(screen_, recognize_):  # the duck exposed on that frame too: its verified tap point (plan risk 158)
        if screen_.kind != "hud" or "duck" not in screen_.targets:
            return None
        found = actions.duck_exposed(recognize_, screen_.targets["duck"])[0]
        return found if actions._near(found, point, actions.DUCK_STILL) else None  # a fixed element: no drift

    def accept(screen_, recognize_):
        return screen_.kind == "hud" and (check is None or bool(check(screen_, recognize_)))

    def guard(screen_, recognize_):  # around the whole duck as recognised on that frame, as the named action
        duck = screen_.targets["duck"]
        return forbidden_word_near(recognize_, duck) or (words(recognize_, duck) if words is not None else None)
    return tap_on_layer(rt, "鸭子图标露在外面、在原处的大世界", accept, point, guard=guard, locate=locate)


def back_through(rt, titles, attempts: int = 3) -> bool:
    """The way back after a task: the back arrow, tapped only on pages whose title starts with one of ``titles``
    (both tap frames, with the forbidden-label check); any other screen stops input."""
    for _ in range(attempts):
        settle_until = time.monotonic() + SETTLE_LOOK
        while True:  # a page whose title is not read yet is read again
            screen, frame, _ = screen_now(rt)
            if frame is None or not rt._frame_still_valid(frame):
                return False
            if not (half_read(screen) and time.monotonic() < settle_until):
                break
            if not rt.pause(SETTLE_STEP):
                return False
        if screen.kind == "hud":
            return True
        title = next((title for title in titles if is_page(screen, title)), None)
        if title is None or not until_settled(rt, lambda: tap_on_page(rt, title, actions.BACK_ARROW),
                                              lambda s, f, r: unread_title(s), SETTLE_LOOK):
            return False
    return False


def tap_on_layer(rt, what: str, accept, point, *, delay: float = .5, verify=None, guard=None, locate=None) -> bool:
    """Tap the fixed ``point`` on a screen that is not a page (e.g. a reward layer that closes on a tap on blank
    space), with the rules of tap_on_page: ``accept(screen, recognize)`` must recognise the layer on the deciding
    frame and again on a fresh confirming frame, no forbidden label may come within FORBIDDEN_MARGIN of the point on
    either, both frames must still be valid, and the tap carries the confirming frame. False when the run stopped;
    LayerMismatch (nothing sent, no second attempt) with the first tap frame that is not the layer; GuardRefusal next
    to a forbidden word. Only a frame voided by a focus change is decided again. ``verify(frame)``, when given, must
    hold on both frames too (e.g. no input strip across the point), else LayerMismatch with that frame.
    ``guard(screen, recognize)``, when given, replaces the forbidden-label check around the point on both frames
    (e.g. around the whole recognised icon); it returns the label that refuses, or None. ``locate(screen,
    recognize)``, when given, is the point verified on each tap frame (None: not there): the deciding frame's and the
    confirming frame's must both lie within actions.CONFIRM_TOLERANCE of ``point`` and of each other, and the tap goes
    to the confirming frame's, not to ``point`` (review p1-exposed r2: a duck that moved a few pixels)."""
    from android.gesture import DecisionExpired
    from android.session import ForegroundChanged
    box = [int(point[0]), int(point[1]), 1, 1]
    if guard is None:
        def guard(_screen, recognize_):
            return _forbidden_near(recognize_, box)
    expiries = Expiries(actions.CONFIRM_DEADLINE_S)
    for _attempt in range(rt.TOUCH_KEY_ATTEMPTS):
        screen, decided, recognize = screen_now(rt)
        if decided is None:
            return False
        found = locate(screen, recognize) if locate is not None else box[:2]
        if not accept(screen, recognize) or (verify is not None and not verify(decided)) \
                or not actions._near(found, box[:2]):
            raise LayerMismatch(f"当前画面不是{what}", screen, decided, recognize)
        word = guard(screen, recognize)
        if word:
            raise GuardRefusal(GUARD_TAP, decided, word)
        if not rt._frame_still_valid(decided):
            continue
        fresh, confirming, recognize_b = screen_now(rt)
        if confirming is None:
            return False
        not_after = decision_deadline(confirming, actions.CONFIRM_DEADLINE_S)  # from its screencap's dispatch
        confirmed = locate(fresh, recognize_b) if locate is not None else box[:2]
        if not accept(fresh, recognize_b) or (verify is not None and not verify(confirming)) \
                or not (actions._near(confirmed, box[:2]) and actions._near(confirmed, found)):
            raise LayerMismatch(f"确认时画面已经不是{what}", fresh, confirming, recognize_b)
        word = guard(fresh, recognize_b)
        if word:
            raise GuardRefusal(GUARD_TAP, confirming, word)
        if not (rt._frame_still_valid(decided) and rt._frame_still_valid(confirming)):
            continue
        try:
            if not rt.action("Click", target=[int(v) for v in confirmed], source_frame=confirming,
                             _not_after=not_after):
                return False
        except (ForegroundChanged, DecisionExpired) as error:
            expiries.note(error, confirming)
            continue
        return rt.pause(delay)
    raise PageMismatch(f"点{what}：" + expiries.text(
        rt.TOUCH_KEY_ATTEMPTS, f"连续 {rt.TOUCH_KEY_ATTEMPTS} 次没能在稳定的画面上确认{what}（焦点在变）"))


TEXT_ACTION = "InputText"  # how a text input is named in logs/android-input.jsonl (AndroidRuntime.TEXT_ACTION)


def input_text_on_screen(rt, text: str, what: str, accept) -> bool:
    """Type ``text`` into the focused field of a recognised screen through the framework's text input (MaaTouch: it
    puts the text on the device's clipboard and sends a paste key; never the host clipboard, `input text` or an
    in-game paste button). Text input is not a touch, but it is input and follows the same rules: decided on a fresh
    focus-confirmed frame that ``accept(screen, frame, recognize)`` takes (the caller's whole expected state, e.g. the
    modal recognised, its field focused and empty), confirmed on a second fresh frame that it also takes, both frames
    still valid, and sent with the confirming frame as its source through send_text (logged intent first, refused
    when a stop is requested or input is halted). The confirmation stands for actions.CONFIRM_DEADLINE_S from the
    confirming capture's screencap dispatch, as a tap's does: past it at the dispatch's last check, nothing is sent
    and this decides again on new frames. False when the run stopped or the input was not sent; FrameMismatch (nothing sent,
    no second attempt) with the first frame that ``accept`` refuses. Only a frame voided by a focus change or a
    confirmation that expired is decided again. Whether the field then holds ``text`` is the caller's to read back."""
    from android.gesture import DecisionExpired
    from android.session import ForegroundChanged
    expiries = Expiries(actions.CONFIRM_DEADLINE_S)
    for _attempt in range(rt.TOUCH_KEY_ATTEMPTS):
        screen, decided, recognize = screen_now(rt)
        if decided is None:
            return False
        if not rt._frame_still_valid(decided):
            continue
        if not accept(screen, decided, recognize):
            raise FrameMismatch(f"要输入文字时画面不是{what}", screen, decided, recognize)
        fresh, confirming, recognize_b = screen_now(rt)
        if confirming is None:
            return False
        not_after = decision_deadline(confirming, actions.CONFIRM_DEADLINE_S)  # from its screencap's dispatch
        if not (rt._frame_still_valid(decided) and rt._frame_still_valid(confirming)):
            continue
        if not accept(fresh, confirming, recognize_b):
            raise FrameMismatch(f"确认输入文字时画面已经不是{what}", fresh, confirming, recognize_b)
        try:
            return send_text(rt, text, confirming, not_after=not_after)
        except (ForegroundChanged, DecisionExpired) as error:
            expiries.note(error, confirming)
            continue
    raise PageMismatch(f"在{what}上输入文字：" + expiries.text(
        rt.TOUCH_KEY_ATTEMPTS, f"连续 {rt.TOUCH_KEY_ATTEMPTS} 次没能在稳定的画面上确认{what}（焦点在变）"))


def send_text(rt, text: str, source_frame, *, not_after) -> bool:
    """One text input decided on ``source_frame``, valid until ``not_after`` (time.monotonic): text that is or holds a
    UID (android.account.uid_shaped) is refused first, never typed and never journalled; everything else (the last
    checks in the order of a touch, the reservation, the input log, the deadline, the dispatch and its outcome) is
    AndroidRuntime.input_text, the only place text is sent to the device."""
    from android.target import UnsupportedInput
    if uid_shaped(text):  # account review round 2, finding 6: its raw text would land in the input journal
        raise UnsupportedInput("要输入的文字像游戏 UID，没有输入，也没有写进输入记录。")
    return rt.input_text(text, source_frame=source_frame, not_after=not_after)
