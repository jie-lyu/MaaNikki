"""邮件 (MaaNikki_Mailbox) on the Android client: the mail's attachments, claimed with one 领取全部 tap (game 3.0).

HUD (the game account told, nothing sent) -> 美鸭梨 menu (duck) -> 邮件 (envelope) ->
- 领取全部 grey: nothing to claim, back to the HUD (a claim recorded for this account has landed: its record cleared);
- 领取全部 lit (first seen on 3.0 on 2026-12-05): one tap for the account told at the start, its per-account record
  written first; then the 「恭喜获得」 layer, closed with one tap on blank space (as 兑换码 closes it), the mail page back
  with 领取全部 grey (read twice), the way back, the record cleared. Fitted from the device run of 2026-12-05 13:50
  (the tap, three frames of the layer after it, the layer closed by the survey probe at the same point, the mail page
  grey after it); the task's own close and what follows it are verified on those saved frames only;
- any other face: stop, nothing tapped.
Every tap goes through the named actions or pages.tap_on_page (decided and confirmed on fresh focus-confirmed frames,
never next to 删除 or other forbidden words). The delete buttons (删除已读) and a single mail's own buttons (领取, 前往,
links) are never tapped. What is verified on the device and what is inferred: docs/android-support-plan.md.
"""
from __future__ import annotations

import re
import time

import cv2

from android import actions, claim_records, pages, redeem, touch_point
from android.claim_records import RecordError

MENU = "美鸭梨"
MAIL = "邮件"
MENU_MAIL = "MaaNikki_Android_MenuMail"
CLAIM_ALL = "MaaNikki_Android_MailClaimAll"
# The claim-all button's face in the 1280x720 frame. Disabled (observed on 2.11 and 3.0): grey, no gold. Enabled
# (3.0, 2026-12-05, three saved frames of one lit button: gold 0.76-0.79, grey 0.006-0.024): brown-gold.
BUTTON_FACE = (285, 652, 190, 40)
# Lit: gold in each third of the face (the lit frames: 0.66-0.86 per third) and little grey (0.006-0.024), so a gold
# strip over part of a grey button is no lit button (Codex p7-mail r1).
ENABLED_GOLD, ENABLED_GRAY_MAX = .4, .15
DISABLED_GOLD, DISABLED_GRAY = .05, .8


def button_state(frame) -> tuple[str, float, float]:
    x, y, w, h = BUTTON_FACE
    hsv = cv2.cvtColor(frame[y:y + h, x:x + w], cv2.COLOR_BGR2HSV)
    golden = cv2.inRange(hsv, (10, 85, 130), (35, 255, 255))
    gold = cv2.countNonZero(golden) / (w * h)
    gray = cv2.countNonZero(cv2.inRange(hsv, (0, 0, 85), (180, 65, 235))) / (w * h)
    third = w // 3
    thirds = [cv2.countNonZero(golden[:, i * third:(i + 1) * third]) / (h * third) for i in range(3)]
    if min(thirds) >= ENABLED_GOLD and gray <= ENABLED_GRAY_MAX:
        return "enabled", gold, gray
    if gold <= DISABLED_GOLD and gray >= DISABLED_GRAY:
        return "disabled", gold, gray
    return "unknown", gold, gray


# The shared 「恭喜获得」 layer's texts (android_monthly.json): no tap on a frame that shows them.
LAYER_TITLE, LAYER_HINT = "MaaNikki_Android_RewardLayerTitle", "MaaNikki_Android_RewardLayerHint"
# After the claim tap, how long the 「恭喜获得」 layer may take to appear, and after closing it the mail page to return.
LAYER_WAIT, AFTER_DISMISS_WAIT = 5, 5
# With a claim recorded, a grey 领取全部 is read again this many seconds later before the record is cleared.
GREY_AGAIN_S = 1.0
# Per game account (android.account.record_path): the claim tap sent and not yet seen to have landed (a later run that
# reads 领取全部 grey clears it). Written right before the tap (RecordError: no tap).
PENDING_NAME = "mail_pending.json"
CLAIM_KEY = "claim_all"
PENDING_BROKEN = ("邮箱领取的安卓领取记录（数据目录里的 config/android/accounts/<账号>/mail_pending.json）读不出或写不进去；"
                  "确认游戏里的邮件附件已经领过之后，删掉这个文件就会重置")


# The way to the HUD before the task and back after it are shared with the other Android tasks (pages.py).
to_hud = pages.to_hud


class Stop(Exception):
    """Something unexpected: report it and send nothing more (not even the way back). ``frames`` are saved."""

    def __init__(self, reason, frames=()):
        super().__init__(reason)
        self.frames = [frame for frame in frames if frame is not None]


def refuse_layer(frame, recognize) -> None:
    """Stop with ``frame`` when it shows the 「恭喜获得」 layer's title or hint (or that check could not run): over a
    page that still reads, too, e.g. after a claim tap (Codex p7-mail r1, finding 1). No back arrow under it, no
    button read through it."""
    for node in (LAYER_TITLE, LAYER_HINT):
        layer = recognize(node)
        if layer is None or actions._hit(layer):
            raise Stop("画面上有奖励层（或检查不了），什么都没点", [frame])


def no_layer(_title, frame, recognize) -> bool:
    """pages.to_hud's ``accept``: refuse_layer on both tap frames of each back arrow."""
    refuse_layer(frame, recognize)
    return True


def layer_seen(recognize) -> bool:
    """The 「恭喜获得」 layer's title or hint read (a check that could not run counts)."""
    return any(result is None or actions._hit(result) for result in (recognize(LAYER_TITLE), recognize(LAYER_HINT)))


def vetoed(check):
    """``check(screen, frame, recognize)`` for pages.wait_screen with refuse_layer first, on every frame waited
    through (Codex p7-mail r2, finding 2)."""
    return lambda screen, frame, recognize: refuse_layer(frame, recognize) or check(screen, frame, recognize)


def plain_accept(frame, recognize) -> bool:
    """tap_on_page's ``accept``: refuse_layer on both tap frames."""
    refuse_layer(frame, recognize)
    return True


def label_in_face(result) -> bool:
    """领取全部's label read, the pixel a tap on it uses (android.touch_point, as the dispatch computes it) inside
    BUTTON_FACE, the face the colour is read from (half-open pixel bounds; Codex p7-mail r3, finding 2)."""
    if not actions._hit(result):
        return False
    x, y = touch_point(actions._box(result))
    fx, fy, fw, fh = BUTTON_FACE
    return fx <= x < fx + fw and fy <= y < fy + fh


# The mail page's own title as OCR reads it on 2.11 and 3.0, whitespace removed: 「邮件7/300i」, 「邮件63/300i」 (also
# read 「邮件 7/300 i」, 「邮件7/300 i」): 邮件, the count of mails, the limit, the info mark. Not merely a title that starts
# with 邮件 (Codex p7-mail r3, finding 1).
MAIL_TITLE = re.compile(r"邮件\d{1,3}/\d{2,3}i?")


def mail_page(screen) -> bool:
    return screen is not None and screen.kind == "page" and bool(MAIL_TITLE.fullmatch(re.sub(r"\s", "", screen.title or "")))


def back_from_mail(rt, *, grey_only: bool = True, carried=None, told=None) -> bool:
    """The way back after the task: 邮件 -> 美鸭梨 -> the HUD, one back arrow per page, never under a reward layer.

    Each step is decided on one look (refuse_layer; the HUD: done): on the 邮件 page (mail_page) the look and both tap
    frames of its arrow must read 领取全部's label in its face and the face grey (a lit or unreadable one contradicts
    the grey reads: Stop, a claim record is then kept; Codex p7-mail r1 finding 2, r2 finding 1); on the menu the
    title must be exactly 美鸭梨; any other page or screen stops with its frame (r2, finding 4). Each arrow is one
    attempt (retry=False) and is followed by a wait, with refuse_layer on every frame, until that page has left:
    the 邮件 page may only lead to 美鸭梨 or the HUD, 美鸭梨 only to the HUD; the page staying up, or anything else,
    stops with that frame (r3, finding 4); every frame of that wait that still shows the mail page must read grey too
    (narrow review, finding 1). No second arrow is ever tapped on the same page.

    ``grey_only=False`` (the start of a run, which may find the mail page lit after an earlier claim, or the menu):
    the same steps without the grey requirement, the reward veto still on every frame (narrow review, finding 2).
    ``carried``: the caller's own first look, decided on instead of a new capture. ``told``: the account told at the
    start; while it is a Binding it must still hold on every look and on both tap frames of each arrow (else Stop
    with that frame: Codex p7-mailfit r2, finding 3).

    Not settled yet, never a contradiction (OCR flicker beside a scene particle): a look whose title or HUD row is not
    read (pages.half_read), or a mail-page look, tap frame or lingering frame whose face reads grey with 领取全部's label
    not read in it (grey: False). Such looks are read again within pages.SETTLE_LOOK, such tap frames decided again
    within it (pages.until_settled); the leave wait waits through them, and through a page fading
    (pages.FADE_ALLOWANCE). A lit or unreadable face, a layer, the account lost or another page still stop at once."""
    def grey(frame, recognize):
        refuse_layer(frame, recognize)
        if not still_told(rt, told):
            raise Stop(ACCOUNT_VOID, [frame])
        if grey_only:
            colour = button_state(frame)[0]
            if colour == "disabled" and not label_in_face(recognize(CLAIM_ALL)):
                return False  # the grey face with its label unread: not settled yet (read again), never tapped on
            if colour != "disabled" or not label_in_face(recognize(CLAIM_ALL)):
                raise Stop("返回时「领取全部」不再是灰的（或读不到），没有点", [frame])
        return True

    def plain(frame, recognize):
        refuse_layer(frame, recognize)
        if not still_told(rt, told):
            raise Stop(ACCOUNT_VOID, [frame])
        return True
    left = None
    for _ in range(3):
        settle_until = time.monotonic() + pages.SETTLE_LOOK
        while True:  # a look not settled yet (half_read, or the grey mail page with its label unread) is read again
            if carried is None:
                screen, frame, recognize = pages.screen_now(rt)
                if frame is None or not rt._frame_still_valid(frame):
                    return False
            else:
                (screen, frame, recognize), carried = carried, None
                if not rt._frame_still_valid(frame):
                    return False
            refuse_layer(frame, recognize)
            if not still_told(rt, told):
                raise Stop(ACCOUNT_VOID, [frame])
            unsettled = pages.half_read(screen) or (left is None and mail_page(screen) and not grey(frame, recognize))
            if not (unsettled and time.monotonic() < settle_until):
                break
            if not rt.pause(pages.SETTLE_STEP):
                return False
        if screen.kind == "hud":
            return True
        if left == MENU or (left == MAIL and not pages.is_exactly(screen, MENU)):
            raise Stop("点了返回箭头之后出现了不该出现的画面，没有点", [frame])
        if left is None and mail_page(screen):
            if not grey(frame, recognize):  # still unread when the look's time ran out
                raise Stop("返回时「领取全部」不再是灰的（或读不到），没有点", [frame])
            title, accept, name = screen.title, grey, MAIL
        elif pages.is_exactly(screen, MENU):
            title, accept, name = MENU, plain, MENU
        else:
            raise Stop("返回时出现了不该出现的画面，没有点", [frame])

        def unsettled_tap(s, f, r, t=title, mail=name == MAIL):
            """A tap frame of that page whose title is not read, or (the mail page) whose grey face's label is not read
            (no layer on it): decided again. Anything else that refused the tap stops."""
            if layer_seen(r):
                return False
            if pages.unread_title(s):
                return True
            return mail and pages.is_exactly(s, t) and button_state(f)[0] == "disabled" \
                and not label_in_face(r(CLAIM_ALL))
        if not pages.until_settled(rt, lambda t=title, a=accept, n=name: pages.tap_on_page(
                rt, t, actions.BACK_ARROW, accept=a, retry=False, exact=True, place=f"「{n}」页面"),
                unsettled_tap, pages.SETTLE_LOOK):
            return False

        def staying(s, f, r, t=title, mail=name == MAIL):
            if s.kind == "page" and pages.same_title(s.title, t):
                if mail:
                    grey(f, r)  # the mail page still showing must still read grey (its label unread: waited through)
                return True
            return pages.half_read(s)  # the title or the HUD row not read yet: neither left nor anything else

        def told_on(check):  # the account on every frame of the wait too (Codex p7-mailfit r3)
            def wrapped(s, f, r):
                if not still_told(rt, told):
                    raise Stop(ACCOUNT_VOID, [f])
                return check(s, f, r)
            return wrapped
        found = pages.wait_screen(
            rt, f"点了「{name}」页面的返回箭头之后等它离开",
            told_on(vetoed(lambda s, f, r, t=title: s.kind == "hud" or (
                s.kind == "page" and not pages.same_title(s.title, t)))),
            told_on(vetoed(staying)), 5, fade=pages.FADE_ALLOWANCE)
        if found is None:
            return False
        carried, left = found, name
    return False


def mail_state(rt, unsettled=None):
    """``(state, frame, title)`` from one fresh frame that is the mail page (mail_page) with the claim-all label in
    its face, else ``(None, frame, None)``: title, label and colour always come from the same frame. ``unsettled(screen,
    frame, state)``, when given: a valid frame it takes (the reading not settled yet: OCR flicker) is replaced by a
    fresh one, within pages.SETTLE_LOOK; the last one counts then. A reward layer stops on any frame."""
    settle_until = time.monotonic() + pages.SETTLE_LOOK
    while True:
        screen, frame, recognize = pages.screen_now(rt)
        if frame is None:
            return None, None, None
        refuse_layer(frame, recognize)
        valid = rt._frame_still_valid(frame)
        read = valid and mail_page(screen) and label_in_face(recognize(CLAIM_ALL))
        state = button_state(frame)[0] if read else None
        if not (valid and unsettled is not None and unsettled(screen, frame, state)
                and time.monotonic() < settle_until):
            return (state, frame, screen.title) if read else (None, frame, None)
        if not rt.pause(pages.SETTLE_STEP):
            return None, None, None


def first_unsettled(screen, _frame, state) -> bool:
    """The first look at the mail page not settled yet: its title not read, or the mail page with 领取全部's label not
    read in its face, or its face's colour neither lit nor grey (a layer stops before this)."""
    return pages.unread_title(screen) or (mail_page(screen) and state in (None, "unknown"))


def again_unsettled(screen, frame, state) -> bool:
    """The second grey read not settled yet: its title not read, or the mail page with 领取全部's label not read while
    the face does not read lit (a lit face is read as such and stops)."""
    return (pages.unread_title(screen) or mail_page(screen)) and state is None \
        and button_state(frame)[0] != "enabled"


def _menu(screen, _frame=None, _recognize=None) -> bool:
    return pages.is_exactly(screen, MENU)  # not 美鸭梨挖掘


def _mail(screen, _frame=None, _recognize=None) -> bool:
    return mail_page(screen)  # 「邮件 7/300 i」


def tell_account(rt):
    """The game account on the HUD (account.identify: separate fresh frames, nothing sent): its Binding, the
    account.Unidentified that says why it cannot be told (only a claim needs it: a grey button is still read and
    reported), or None when the run stopped."""
    from android import account
    try:
        return account.identify(rt)
    except account.Unidentified as error:
        return error


def run(rt) -> bool:
    from navigation.models import NavigationError
    claimed = None
    try:
        start = []
        first = pages.screen_now(rt)
        if first[1] is None:
            return False
        refuse_layer(first[1], first[2])
        if mail_page(first[0]) or pages.is_exactly(first[0], MENU):
            # Started on the mail page or the menu (e.g. after a claim stopped there): this task's own way back, with
            # the reward veto on every frame (narrow review, finding 2); a refusal is reported as to_hud's is.
            try:
                back = back_from_mail(rt, grey_only=False, carried=first)
            except pages.GuardRefusal:
                raise
            except (Stop, pages.PageMismatch) as error:
                frames = error.frames if isinstance(error, Stop) else [getattr(error, "frame", None)]
                start.append((frames[0] if frames else None, str(error)))
                back = False
            if not back:
                for frame, reason in start:
                    rt.diagnostic("android_mailbox_start", f"开始时不在大世界，也没法安全地回去：{reason}", image=frame)
                return fail(rt, "没能回到大世界")
        elif not to_hud(rt, rejected=lambda frame, reason: start.append((frame, reason)), accept=no_layer,
                        first=first, single=True):
            for frame, reason in start:  # the screen the task would not start from (e.g. a popup)
                rt.diagnostic("android_mailbox_start", f"开始时不在大世界，也没法安全地回去：{reason}", image=frame)
            return fail(rt, "没能回到大世界")
        told = tell_account(rt)
        if told is None or rt.stopped:
            return False
        # The strict duck tap, not the named action: that one cancels a quit dialog and goes on (decision 2), and a
        # quit dialog between the start and this tap must stop the task with its frame instead.
        if not pages.tap_duck(rt, check=lambda _screen, recognize: not layer_seen(recognize)):
            return False
        # Each wait stops at once on a recognised screen that is neither the one being left nor the one expected.
        # Game 3.0: ~0.6 s after the duck tap the menu may still be fading in (its arrow dimmed; device session 2).
        # A title or HUD row not read yet (pages.half_read) is neither the menu nor anything else: waited through.
        if pages.wait_screen(rt, "打开美鸭梨菜单", vetoed(_menu),
                             vetoed(lambda s, f, r: s.kind == "hud" or pages.half_read(s)), 5,
                             fade=pages.FADE_ALLOWANCE) is None:
            return False
        # A tap frame of the menu (or with its title unread) without the envelope read is decided again
        # (pages.until_settled); anything else that refused the tap stops at once.
        if not pages.until_settled(
                rt, lambda: pages.tap_on_page(rt, MENU, MENU_MAIL, exact=True, retry=False, accept=plain_accept),
                lambda s, f, r: (pages.is_exactly(s, MENU) or pages.unread_title(s)) and not layer_seen(r),
                pages.SETTLE_LOOK):
            return False
        # The mail page read with a title that starts with 邮件 but is not yet its whole title (a misread count), or
        # with its title unread: waited through.
        if pages.wait_screen(rt, "打开邮件页面", vetoed(_mail), vetoed(lambda s, f, r: _menu(s) or pages.is_page(s, MAIL)
                                                                    or pages.unread_title(s)), 5) is None:
            return False
        claimed = claim(rt, told)
    except (Stop, actions.ScreenUnrecognised, NavigationError) as error:  # PageMismatch, FrameMismatch, guard too
        stopped(rt, error)
    except RecordError as error:
        return fail(rt, str(error))
    # The way back only after a successful result: after a stop, a guard refusal, the claim tap or a fatal error
    # (raised past this point, e.g. the device stopped answering) nothing more is sent.
    if not claimed:
        return False
    try:
        if is_stopped(rt) or not back_from_mail(rt, told=told):
            return fail(rt, "没能回到大世界")
        if is_stopped(rt):
            return False
        # Grey on two reads and on every mail-page frame of the way back: a claim recorded for this account landed.
        clear_landed(rt, told)
        if is_stopped(rt):
            return False
        if claimed == "claimed" and not told.valid(rt):  # the claim's account must still hold when it is reported
            return fail(rt, "领取之后焦点变过，没法确认还是同一个账号")
        # Only now: after the way back and the record (Codex p7-mail r2, finding 3).
        rt.log("邮箱领取：领取了邮件附件（点了一次「领取全部」，关掉了奖励层）。" if claimed == "claimed"
               else "邮箱没有可领取的附件。")
    except Stop as error:
        return stopped(rt, error)
    except RecordError as error:
        return fail(rt, str(error))
    except (actions.ScreenUnrecognised, NavigationError) as error:
        return stopped(rt, error, None if isinstance(error, pages.GuardRefusal) else "没能回到大世界")
    return True


def stopped(rt, error, reason=None) -> bool:
    """Report one of this task's stops with its frames saved (a Stop's frames, else the refusing frame an error
    carries). The user message is ``reason`` or the error's own fixed text; a guard refusal's OCR'd row goes to the
    diagnostic only."""
    frames = error.frames if isinstance(error, Stop) else [getattr(error, "frame", None)]
    for index, frame in enumerate(frame for frame in frames if frame is not None):
        rt.diagnostic(f"android_mailbox_stop_{index}", pages.diagnostic_reason(error), image=frame)
    return fail(rt, reason or str(error))


def data_root():
    from android.paths import DATA_ROOT
    return DATA_ROOT


class PendingClaim(claim_records.PendingRecord):
    """The claim-all tap sent for one game account (``binding``: android.account.Binding) and not yet seen to have
    landed (PENDING_NAME, the one key CLAIM_KEY; claim_records.PendingRecord)."""

    def __init__(self, root, binding):
        super().__init__(root, binding, PENDING_NAME, (CLAIM_KEY,), PENDING_BROKEN)


def sent_inputs():
    """claim_records.sent_inputs (here, so that the tests can count this task's inputs)."""
    return claim_records.sent_inputs()


def clear_landed(rt, told) -> None:
    """领取全部 read grey: a claim recorded for the account told at the start has landed (or was done by hand), so
    its record is cleared. Kept (the safe side: it only refuses a claim) when the account was not told or the focus
    changed since; RecordError when the record cannot be read or written."""
    from android import account
    if isinstance(told, account.Binding) and told.valid(rt):
        pending = PendingClaim(data_root(), told)
        if recorded(pending):  # no record yet: nothing is written (not even its lock file)
            # The stop and the account checked again under the record's lock, right before the removal (Codex
            # p7-mail r3, finding 3).
            pending.clear(CLAIM_KEY, when=lambda: not is_stopped(rt) and told.valid(rt))


def recorded(pending) -> bool:
    """Whether the record file exists; RecordError (a fixed text, no path) when that cannot even be told."""
    try:
        return pending.path.exists()
    except OSError as error:
        raise RecordError(PENDING_BROKEN) from error


def is_stopped(rt) -> bool:
    """The run was stopped, also between the client publishing stop.request and the tasker stopping (rt.stopped
    reads only the tasker): nothing more is reported then (Codex p7-mail r1, finding 3)."""
    from android.device import android_user_stop
    return rt.stopped or android_user_stop()


ACCOUNT_VOID = "开始时认出游戏账号之后焦点变过，没法确认还是同一个账号，没有再点"


def still_told(rt, told) -> bool:
    """True unless ``told`` is a Binding that no longer holds (an account that was not told has nothing to lose)."""
    from android import account
    return not isinstance(told, account.Binding) or told.valid(rt)


def has_record(rt, told) -> bool:
    """A claim recorded for the account told at the start (a still-valid Binding); RecordError when unreadable."""
    from android import account
    if not (isinstance(told, account.Binding) and told.valid(rt)):
        return False
    pending = PendingClaim(data_root(), told)
    return recorded(pending) and CLAIM_KEY in pending.keys()


def claim_ready(rt, binding):
    """``accept(frame, recognize)`` for the claim tap, on each tap frame (pages.tap_on_page has checked the 邮件
    title and found 领取全部's label in place): the button's face lit (button_state), no reward layer read, no forbidden
    label within pages.FORBIDDEN_MARGIN of the whole face (GuardRefusal: 删除已读 sits left of it), and the account told
    at the start still holding."""
    def accept(frame, recognize):
        if button_state(frame)[0] != "enabled" or not label_in_face(recognize(CLAIM_ALL)) or not binding.valid(rt):
            return False
        for node in (LAYER_TITLE, LAYER_HINT):
            layer = recognize(node)
            if layer is None or actions._hit(layer):
                return False
        word = pages._forbidden_near(recognize, list(BUTTON_FACE))
        if word:  # the label read goes to the diagnostic only (pages.diagnostic_reason)
            raise pages.GuardRefusal(pages.GUARD_TAP, frame, word)
        return True
    return accept


def is_claim_layer(screen, recognize) -> bool:
    """The 「恭喜获得」 layer after the claim, positively: the screen unrecognised (no page, HUD, modal or quit dialog),
    the 「重复登录提醒」, quit-title, 取消 and modal-close checks all ran and found nothing, and the layer's title and its
    bottom hint are read in their places. The mail page beneath is dimmed past reading on the device run's frames (its
    title read 「解①」, 「邮件 4V300①」 or nothing), so it is no landmark; the layer is only accepted right after the claim
    tap from the mail page (close_claim_layer), never at the start (Codex p7-mailfit r1, finding 1)."""
    if screen is None or screen.kind != "unknown":
        return False
    if actions.duplicate_login(recognize) is not False:
        return False
    # The HUD duck and the back arrow too: a guarded HUD (a banner over it) or a page also reads as unknown (Codex
    # p7-mailfit r2, finding 2); none of the five reads on the device run's layer frames.
    for node in (actions.QUIT_TITLE, actions.QUIT_CANCEL, actions.MODAL_CLOSE, actions.HUD_DUCK, actions.BACK_ARROW):
        result = recognize(node)
        if result is None or actions._hit(result):
            return False
    return actions._hit(recognize(LAYER_TITLE)) and actions._hit(recognize(LAYER_HINT))


# OCR's reading of empty background in redeem.DISMISS_CLEAR on the device run's layer frames (3 of 6, below the hit
# threshold, in all_results only): 「FE」 0.250, 「HME」 0.177, 「B」 0.167, each boxed as the whole region.
BLANK_NOISE_SCORE, BLANK_NOISE_LENGTH = .3, 3


def blank_at_point(recognize) -> bool:
    """Nothing read around redeem.DISMISS_POINT (redeem.DISMISS_CLEAR; the check ran), in the hit rows and in every raw
    row below the threshold too (all_results: Codex p7-mailfit r2, finding 1), except OCR's empty-background reading:
    a row boxed as exactly the whole region, at most BLANK_NOISE_LENGTH characters, none of them CJK, scored below
    BLANK_NOISE_SCORE. Any other row, a localized one in particular (a 「前往」 button), is not blank."""
    result = recognize(actions.PAGE_TITLE, {"roi": list(redeem.DISMISS_CLEAR), "expected": ".+"})
    if result is None:
        return False
    rows = list(getattr(result, "all_results", None) or [])
    if getattr(result, "hit", False):
        rows += [row for row in pages._rows(result) if row is not None]
    for row in rows:
        text = str(getattr(row, "text", "") or "").strip()
        if not text:
            continue
        box = [int(v) for v in (getattr(row, "box", None) or [])]
        score = float(getattr(row, "score", 1) or 0)
        if not (box == list(redeem.DISMISS_CLEAR) and len(text) <= BLANK_NOISE_LENGTH and not actions._cjk(text)
                and score < BLANK_NOISE_SCORE):
            return False
    return True


# The pixels around the dismissal point must be plain on both tap frames (Codex p7-mailfit r3): the survey probe's
# reviewed patch check (scripts/android/probe.py patch_plain): a 33 px square, grey-level std at most 16 and at most 8
# Canny edge pixels, here counted in the grey image and in each colour channel (a button drawn in a colour as bright
# as the background has no grey edge: narrow review). The device run's six layer frames: grey std 12.4-14.5, no
# edge pixel in grey or in any channel.
PLAIN_HALF, PLAIN_MAX_STD, PLAIN_MAX_EDGES, PLAIN_CANNY = 16, 16.0, 8, (60, 150)


def point_plain(frame) -> bool:
    """No icon, button or text drawn around redeem.DISMISS_POINT on ``frame`` (PLAIN_*)."""
    import numpy as np
    if frame is None or getattr(frame, "ndim", 0) != 3:
        return False
    x, y = redeem.DISMISS_POINT
    h, w = frame.shape[:2]
    patch = frame[max(0, y - PLAIN_HALF):min(h, y + PLAIN_HALF + 1), max(0, x - PLAIN_HALF):min(w, x + PLAIN_HALF + 1)]
    grey = cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY)
    planes = [grey] + [np.ascontiguousarray(patch[:, :, channel]) for channel in range(3)]
    return float(np.std(grey)) <= PLAIN_MAX_STD and all(
        int(np.count_nonzero(cv2.Canny(plane, *PLAIN_CANNY))) <= PLAIN_MAX_EDGES for plane in planes)


def close_claim_layer(rt, told) -> bool:
    """After the claim tap: the 「恭喜获得」 layer waited for (the mail page still showing, or nothing recognised, in
    between; LAYER_WAIT), closed with one tap at redeem.DISMISS_POINT (pages.tap_on_layer, on both tap frames: the
    layer (is_claim_layer), nothing read around the point (blank_at_point), the pixels there plain (point_plain), no
    input strip (redeem.strip_open) and
    the account told at the start still holding; no second attempt), then the mail page waited for (the layer still
    showing, or nothing recognised, in between; AFTER_DISMISS_WAIT): True when that page reads 领取全部 grey and the
    account still holds. Anything else (another screen, the layer staying, the button not grey, a focus change since
    the account was told) stops with that frame (FrameMismatch or Stop; the claim record is kept)."""
    # Waited through too: the page under the layer read with a title that starts with 邮件 (its count misread), or a
    # page or the HUD fading (the layer dimming the page as it comes up).
    found = pages.wait_screen(rt, "点了「领取全部」之后等奖励层", lambda s, f, r: is_claim_layer(s, r),
                              lambda s, f, r: pages.is_page(s, MAIL) or pages.fading(s, r), LAYER_WAIT)
    if found is None or is_stopped(rt):
        return False

    def accept(screen, recognize):
        return is_claim_layer(screen, recognize) and blank_at_point(recognize) and told.valid(rt)
    # A tap frame with only one of the layer's texts read (partial_layer), the account still told, is decided again
    # within pages.SETTLE_LOOK; any other refusal (text or a control at the point, the strip, another screen) stops.
    if not pages.until_settled(
            rt, lambda: pages.tap_on_layer(rt, "领取邮件附件后的「恭喜获得」奖励层", accept, redeem.DISMISS_POINT,
                                           verify=lambda frame: not redeem.strip_open(frame) and point_plain(frame)),
            lambda s, f, r: partial_layer(s, r) and told.valid(rt), pages.SETTLE_LOOK):
        return False
    if is_stopped(rt):
        return False
    # Done only on the mail page reading grey: the page back with its label unread or its button not yet grey (the
    # claim landing) is waited through until AFTER_DISMISS_WAIT, then stops with that frame.
    back = pages.wait_screen(
        rt, "关掉奖励层之后等邮件页面",
        lambda s, f, r: mail_page(s) and label_in_face(r(CLAIM_ALL)) and not layer_seen(r)
        and button_state(f)[0] == "disabled",
        lambda s, f, r: is_claim_layer(s, r) or (mail_page(s) and not layer_seen(r)), AFTER_DISMISS_WAIT)
    if back is None:
        return False
    if not told.valid(rt):
        raise Stop("领取之后焦点变过，没法确认还是同一个账号，没有再点", [back[1]])
    if button_state(back[1])[0] != "disabled":  # done requires it: kept as the last word before True
        raise Stop("关掉奖励层后「领取全部」不是灰的，没有再点", [back[1]])
    return True


def claim_unsettled(rt, told, title, screen, frame, recognize) -> bool:
    """A claim tap frame not settled yet: the mail page with the title the lit button was read with, its face lit, no
    reward layer, the account still told, and 领取全部's label not read in its face."""
    return (mail_page(screen) and pages.same_title(screen.title, title) and button_state(frame)[0] == "enabled"
            and not label_in_face(recognize(CLAIM_ALL)) and not layer_seen(recognize) and still_told(rt, told))


def partial_layer(screen, recognize) -> bool:
    """is_claim_layer's screen with only one of the layer's two texts read (OCR flicker): not settled yet, never
    tapped on."""
    if screen is None or screen.kind != "unknown" or actions.duplicate_login(recognize) is not False:
        return False
    for node in (actions.QUIT_TITLE, actions.QUIT_CANCEL, actions.MODAL_CLOSE, actions.HUD_DUCK, actions.BACK_ARROW):
        result = recognize(node)
        if result is None or actions._hit(result):
            return False
    title, hint = recognize(LAYER_TITLE), recognize(LAYER_HINT)
    if title is None or hint is None:
        return False
    return actions._hit(title) != actions._hit(hint)


def claim_all(rt, frame, told, title) -> bool:
    """领取全部 read lit on ``frame``: one tap for the account ``told`` at the start, then stop (False: unfinished).

    Refused, with nothing sent (Stop: the frame saved, no way back, the reason reported): an account that could not
    be told, a focus change since it was told, a record that cannot be read (RecordError), or a claim already recorded
    for it and not seen to land since. Otherwise the record (PendingClaim, CLAIM_KEY) is written before the tap,
    taken back only when the input count proves nothing went down (claim_records.take_back_if_unsent), and kept after
    a sent tap until a later run reads 领取全部 grey. The tap: pages.tap_on_page on 领取全部's label, decided and
    confirmed on two fresh frames that both pass claim_ready, retry=False (a tap frame that does not agree stops),
    the confirming frame's deadline. Then close_claim_layer: True once the layer is closed and the mail page reads
    grey again; the record is cleared only later, after a second grey read and the way back (claim, run)."""
    from android import account
    if isinstance(told, account.Unidentified):
        raise Stop(f"{account.refusal(told)}，不知道是哪个账号的领取记录，没有点「领取全部」", [frame, *told.frames])
    if not told.valid(rt):
        raise Stop("开始时认出游戏账号之后焦点变过，没法确认还是同一个账号，没有点「领取全部」", [frame])
    pending = PendingClaim(data_root(), told)
    if CLAIM_KEY in pending.keys():
        raise Stop("之前点过一次「领取全部」，之后没有看到它变灰；为免重复，这次没有再点。如果其实没有领到，"
                   "请在游戏里手动领取一次，之后会自动恢复", [frame])
    pending.mark(CLAIM_KEY)  # before the tap: a record that cannot be written sends nothing
    before = sent_inputs()
    try:
        # On the page with exactly the title read with the lit button (whitespace aside), on both tap frames.
        # A tap frame of that page, lit, no layer, the account still told, whose label is not read in the face (OCR
        # flicker) is decided again within pages.SETTLE_LOOK (pages.until_settled); both tap frames still need it all.
        sent = pages.until_settled(
            rt, lambda: pages.tap_on_page(rt, title, CLAIM_ALL, retry=False, exact=True, place="「邮件」页面",
                                          accept=claim_ready(rt, told)),
            lambda s, f, r: claim_unsettled(rt, told, title, s, f, r), pages.SETTLE_LOOK)
    except BaseException:  # a mismatch, a guard refusal, a stop, a device error: kept unless provably unsent
        claim_records.take_back_if_unsent(before, sent_inputs(), lambda: pending.clear(CLAIM_KEY))
        raise
    if not sent:  # the run stopped: before or after the send
        claim_records.take_back_if_unsent(before, sent_inputs(), lambda: pending.clear(CLAIM_KEY))
        return False
    if is_stopped(rt):
        return False
    return close_claim_layer(rt, told) and not is_stopped(rt)


def claim(rt, told):
    """The mail page's 领取全部: lit, claimed once (claim_all); grey, nothing to claim. After a claim, or with a claim
    recorded for this account, the button must read grey again GREY_AGAIN_S later, so one transient grey frame cannot
    clear a record (Codex p7-mail r1, finding 2); the record itself is cleared only after the way back (run). Returns
    "claimed" or "grey" to go back, a false value when the run stopped or the claim did not finish. Both reads wait out
    OCR flicker within pages.SETTLE_LOOK (first_unsettled, again_unsettled); a lit second read still stops at once."""
    state, frame, title = mail_state(rt, first_unsettled)
    if frame is None:
        return False
    if state is None:
        raise Stop("邮件页面上找不到「领取全部」", [frame])
    claimed = False
    if state == "enabled":
        if not claim_all(rt, frame, told, title):
            return False
        claimed = True
    elif state != "disabled":
        raise Stop("「领取全部」按钮的状态认不出", [frame])
    if claimed or has_record(rt, told):
        if not rt.pause(GREY_AGAIN_S):
            return False
        again, frame, _title = mail_state(rt, again_unsettled)
        if frame is None:
            return False
        if again != "disabled":
            raise Stop("「领取全部」一会儿灰一会儿不是灰的，没有点", [frame])
        if not still_told(rt, told):  # the claim's (or the record's) account, on the second grey read too
            raise Stop(ACCOUNT_VOID, [frame])
    if is_stopped(rt):
        return False
    return "claimed" if claimed else "grey"


def fail(rt, reason) -> bool:
    from android.device import android_user_stop
    if not rt.stopped and not android_user_stop():  # a user stop is no failure
        rt.log(f"邮箱领取：{reason}，本项未完成。")
    return False
