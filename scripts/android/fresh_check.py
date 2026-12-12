"""Check freshly captured device frames against what the Android code knows about the open-world HUD; not part of the
offline suite. No device, no input: it reads saved frames only.

    python -I -X utf8 scripts/android/fresh_check.py DIR [--label TEXT ...] [--max-frames N] [--max-seconds S]
        [--max-rss-mb MB]

DIR: a folder of 1280x720 PNG/JPG frames (e.g. ones probe.py's read-only ``capture`` saved), searched recursively;
frames whose UID corner is masked (diagnostic images) are skipped. No path is ever printed (a file or folder name may
hold a UID): a frame is named by its ordinal, "frame": N for the Nth PNG/JPG file under DIR in sorted path order
(1-based, skipped files counted), and errors name no path. A --label that is or holds a UID (account.uid_shaped, or
text account.scrub would mask) or holds 8 or more digits in a row anywhere ("player" + digits too) is refused before
anything is read, and the refusal does not repeat it. An exception from the judge stops the run with its type and the
frame ordinal only (probe.JudgeFailed: caught inside the probe action, so the binding prints nothing). A thin
wrapper: every rule below is the existing function the tasks call, nothing is re-implemented. Per frame (one JSON
line):
  - screen: android.actions.read_screen; on the HUD, android.move.classify (the walker's class and reason);
  - labels: the shortcut labels the full-frame OCR pass read in place (move.read_rows; MIN_LABELS needed), the ones
    not read, and every OCR row in the label band at the top (y 40-110, any x, any score) with its text and box: the
    label row is game UI, and this is what a new label set is derived from;
  - outside: OCR rows outside the HUD's text regions (overlay text that refuses the frame), text scrubbed
    (android.account.scrub) and never from the UID corner; misread block count; prompt column (prompt_verdict,
    the hexagon icon and the gold line found or not);
  - minimap: the chevron at the default pivot (MinimapReader.present); tracker rows (quest names, distance rows,
    name_only); the walker's first-frame rule (move.first_frame_rule) for the map-opening tap (map not known), on 星海
    and on another map; the contacts' clearance (move.contacts_clear: joystick, jump, bell; teleport.prompt_clear:
    minimap tap, bell);
  - uid: per OCR row in the UID corner only its box, digit count, in_slot / in_footer and whether it is the ping, never
    its text; the account reader's verdict (account.read_uid, as identify does on one capture): identified or the
    refusal reason, and the digit count. Never a UID or an account key;
  - shortcuts: actions.locate_shortcut for 商城, 奇迹之旅, 奇想日历, 换装 (and each --label) with the tap target and
    the forbidden-word guard (pages.forbidden_word_near); the bell button (teleport.HUD_BELL) against
    crystal_route.BELL_POINT; the duck.
Then a summary, built from counters updated as each frame's result arrives (nothing per frame is kept but the
previous frame's account key, for the pair check), serialised and printed inside the guarded replay (its last
wall-time and memory checks cover them): screen and walker classes, refusal reasons with counts, how often each known
label was read in place, the distinct label-band texts, how many frames the account reader identified and how many distinct accounts they name
("account 1", ...: counts only), and how many consecutive HUD frame pairs agree (identify reads two).

One recognizer for the whole run through scripts/android/replay.py (its frame, wall-time and memory limits; defaults
here 60 frames, 300 s). Run it in the foreground and never two at once.
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import re
import sys
import types
import unicodedata

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts" / "android"))

LABEL_BAND_Y = (40, 110)  # OCR rows centred in this band (any x) are printed: the label row, derived from frames
RULE_CONTEXTS = ("open_map", "starsea", "other_map")


def _centre_y(box) -> float:
    return box[1] + box[3] / 2


def _overlaps(box, area) -> bool:
    x, y, w, h = box
    return x < area[2] and area[0] < x + w and y < area[3] and area[1] < y + h


def band_rows(raw):
    """The OCR rows centred in the label band (LABEL_BAND_Y, any x): [scrubbed text, box]."""
    from android import account
    return [[account.scrub(text), box] for text, box in raw if LABEL_BAND_Y[0] <= _centre_y(box) <= LABEL_BAND_Y[1]]


def uid_slot(raw):
    """Every OCR row touching the UID corner (move.HUD_REGIONS' uid area): box, digit count, slot checks; no text."""
    from android import account, move
    area = dict(move.HUD_REGIONS)["uid"]
    rows = []
    for text, box in raw:
        if not _overlaps(box, area):
            continue
        normal = unicodedata.normalize("NFKC", text).strip()
        cy = _centre_y(box)
        ping = bool(move.PING_FORM.fullmatch(normal)) and box[0] >= move.PING_PLACE[0] \
            and box[0] + box[2] <= move.PING_PLACE[1] and move.PING_PLACE[2] <= cy <= move.PING_PLACE[3]
        rows.append({"box": box, "digits": sum(ch.isdigit() for ch in normal), "in_slot": account.in_slot(box),
                     "in_footer": account.in_footer(box), "ping": ping})
    return rows


def judge(recognize, image, extra_labels=()):
    """(report, reading) for one frame: the printed report and, for the account summary, None (not the HUD) or
    account.read_uid's verdict as (the account key or None, reason): the digits are turned into the salted key here
    and never returned, nor do they enter the report."""
    from android import account, actions, move, pages, teleport
    from android.crystal_route import BELL_POINT
    from android.minimap import MinimapReader
    screen = actions.read_screen(recognize)
    report = {"screen": screen.kind, "screen_reason": screen.reason}
    if screen.kind == "page":
        report["title"] = account.scrub(screen.title)
    if screen.kind != "hud":
        return report, None
    seen = {}

    def kept(node, override=None, image=None):  # the walker's full-frame pass, run once and reused below
        if image is not None:  # account.read_uid's enlarged UID slot
            return recognize(node, override, image=image)
        if node == move.SCREEN_TEXT and override is None:
            if "text" not in seen:
                seen["text"] = recognize(node)
            return seen["text"]
        return recognize(node, override) if override else recognize(node)

    verdict = move.classify(screen, kept, image)
    rows = move.read_rows(kept(move.SCREEN_TEXT))
    uid_area = dict(move.HUD_REGIONS)["uid"]
    report["walker"] = {"kind": verdict.kind, "reason": verdict.reason}
    report["labels"] = {
        "read_in_place": [move.LABEL_CENTRES[i][0] for i in sorted(rows.read_labels)],
        "not_read": [label for i, (label, _x) in enumerate(move.LABEL_CENTRES) if i not in rows.read_labels],
        "counted": rows.labels, "min": move.MIN_LABELS,
        "band_rows": band_rows(rows.raw),
    }
    report["outside"] = [[account.scrub(text), box] for text, box in rows.outside if not _overlaps(box, uid_area)]
    report["outside_in_uid_corner"] = sum(_overlaps(box, uid_area) for _text, box in rows.outside)
    report["misread_blocks"] = rows.misread
    report["foreign_uid_blocks"] = rows.foreign_uid
    column = {"rows": len(rows.column), "icon": move.prompt_icon(image) is not None,
              "line": move.prompt_line(image) is not None}
    if rows.column:
        column["why"] = move.prompt_verdict(rows.column, image)[0] or "ok"
    report["prompt_column"] = column
    obs = teleport.observation(types.SimpleNamespace(frame=image, at=0.0), verdict)
    names, distances = move.tracker_parts(obs)
    report["tracker"] = {"names": [account.scrub(name) for name in names], "distances": distances,
                         "name_only": verdict.name_only, "quest_distance": verdict.quest_distance}
    report["minimap_chevron_at_pivot"] = MinimapReader.present(image)
    rules = {}
    for context, map_id, unknown_ok in zip(RULE_CONTEXTS, (None, "starsea", "miraland"), (True, False, False)):
        outcome, reason, _shape = move.first_frame_rule(obs, MinimapReader, map_id, map_unknown_ok=unknown_ok)
        rules[context] = [outcome, reason]
    report["first_frame_rule"] = rules
    report["clear"] = {
        "joystick": move.contacts_clear(obs), "jump": move.contacts_clear(obs, jump=True),
        "bell_walk": move.contacts_clear(obs, bell=move.RuntimeIo.BELL_POINT),
        "minimap_tap": teleport.prompt_clear(obs, *teleport.minimap_disc()),
        "bell_tap": teleport.prompt_clear(obs, BELL_POINT, move.BELL_RADIUS_PX, contact="bell"),
    }
    report["minimap_tap_blockers"] = teleport.prompt_blockers(obs, *teleport.minimap_disc())  # digits masked
    report["minimap_tap_left_out"] = teleport.prompt_left_out(obs, *teleport.minimap_disc())  # risk 547's log
    report["uid_slot"] = uid_slot(rows.raw)
    digits, reason = account.read_uid(screen, kept, image)
    report["account"] = {"identified": digits is not None, "reason": reason,
                         "digit_count": None if digits is None else len(digits)}
    shortcuts = {}
    for label in (*actions.HUD_SHORTCUTS.values(), *extra_labels):
        found = actions.locate_shortcut(recognize, label)
        if found is None:
            shortcuts[label] = None
            continue
        target, window_x = found
        word = pages.forbidden_word_near(recognize, target)
        shortcuts[label] = {"target": target, "window_x": window_x, "guard": account.scrub(word) if word else None}
    report["shortcuts"] = shortcuts
    bell = recognize(teleport.HUD_BELL)
    bell_box = actions._box(bell) if actions._hit(bell) else None
    report["bell"] = {"box": bell_box, "at_bell_point": actions._near(bell_box, BELL_POINT)}
    report["duck"] = screen.targets.get("duck")
    return report, (None if digits is None else account.account_key(digits), reason)


def ordered(counter) -> dict:
    """{value: count}, most frequent first."""
    return dict(counter.most_common())


class Tally:
    """The run's counts, updated as each frame's (report, reading) arrives: no report and no reading is kept, only
    the previous frame's account key (for the consecutive-pair check); the account part counts per account key
    (judge's verdict carries account.account_key, never the digits), and is printed as "account 1", ... (counts only, as
    account_frames.summarise)."""

    def __init__(self):
        from android import move
        self.frames = 0
        self.screens, self.walker, self.walker_reasons, self.band = Counter(), Counter(), Counter(), Counter()
        self.first_frame_rule = {context: Counter() for context in RULE_CONTEXTS}
        self.label_read_in_place = {label: 0 for label, _x in move.LABEL_CENTRES}
        self.shortcut_found = {}
        self.hud, self.refused, self.accounts = 0, Counter(), Counter()
        self.previous_key, self.pairs = None, 0

    def add(self, report, reading) -> None:
        self.frames += 1
        self.screens[report["screen"]] += 1
        if "walker" in report:
            self.walker[report["walker"]["kind"]] += 1
            if report["walker"]["reason"]:
                self.walker_reasons[report["walker"]["reason"]] += 1
            for context in RULE_CONTEXTS:
                self.first_frame_rule[context][" ".join(filter(None, report["first_frame_rule"][context]))] += 1
            for label in set(report["labels"]["read_in_place"]):
                if label in self.label_read_in_place:
                    self.label_read_in_place[label] += 1
            self.band.update(text for text, _box in report["labels"]["band_rows"])
            for label, found in report["shortcuts"].items():
                self.shortcut_found[label] = self.shortcut_found.get(label, 0) + (found is not None)
        key = None
        if reading is not None:
            self.hud += 1
            key, reason = reading  # judge's verdict: the account key, never the digits
            if key is None:
                self.refused[reason] += 1
            else:
                self.accounts[key] += 1
        if key is not None and key == self.previous_key:
            self.pairs += 1
        self.previous_key = key

    def summary(self) -> dict:
        named = {f"account {index + 1}": count
                 for index, count in enumerate(sorted(self.accounts.values(), reverse=True))}
        return {
            "frames": self.frames,
            "screens": ordered(self.screens),
            "walker": ordered(self.walker),
            "walker_reasons": ordered(self.walker_reasons),
            "first_frame_rule": {context: ordered(self.first_frame_rule[context]) for context in RULE_CONTEXTS},
            "label_read_in_place": dict(self.label_read_in_place),
            "label_band_texts": ordered(self.band),
            "shortcut_found": dict(self.shortcut_found),
            "account": {"hud": self.hud, "read": sum(self.accounts.values()), "refused": dict(self.refused),
                        "accounts": named},
            "consecutive_pairs_agreeing": self.pairs,
        }


LABEL_DIGIT_RUN = re.compile(r"\d{8}")  # 8 or more digits in a row anywhere in a --label, letters around them or not


def refused_label(labels) -> bool:
    """Whether any of ``labels`` is or holds a UID (account.uid_shaped, or text account.scrub masks) or holds a run of
    8 or more digits anywhere (NFKC-normalised), also inside a word ("player" + a UID; riding review round 2, finding
    1): a label is printed as a key of the frame report and the summary."""
    from android import account
    return any(account.uid_shaped(label) or account.scrub(label) != label
               or LABEL_DIGIT_RUN.search(unicodedata.normalize("NFKC", label)) for label in labels)


def frame_paths(folder: Path):
    """The PNG/JPG files under ``folder`` (recursive), lazily: the guard's collect lists them under its frame limit
    and sorts them, and a frame's ordinal is its place in that sorted list."""
    return (p for p in folder.rglob("*") if p.suffix.lower() in (".png", ".jpg") and p.is_file())


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("dir")
    parser.add_argument("--label", action="append", default=[], help="another shortcut label to locate")
    import replay
    replay.add_arguments(parser)
    parser.set_defaults(max_frames=60, max_seconds=300.0)
    args = parser.parse_args(argv)
    if refused_label(args.label):
        print("refused: a --label is or holds a UID (not shown); nothing was read", file=sys.stderr)
        return 2
    folder = Path(args.dir)
    if not folder.is_dir():
        print("refused: the frame folder does not exist or is not a folder (path not shown)", file=sys.stderr)
        return 2
    from account_frames import unmasked
    tally = Tally()
    ordinal = {}
    current = [None]

    def judge_frame(recognizer, path, image):
        current[0] = ordinal[path]
        return recognizer.on_one_frame(lambda recognize: judge(recognize, image, args.label))

    try:
        with replay.Replay(limits=replay.limits_from(args)) as session:
            frames = session.guard.collect(frame_paths(folder))
            ordinal = {path: index + 1 for index, path in enumerate(frames)}
            for path, (report, reading) in session.run(frames, judge_frame, accept=unmasked):
                tally.add(report, reading)
                print(json.dumps({"frame": ordinal[path], **report}, ensure_ascii=False), flush=True)
            # The summary, its JSON and its output inside the block: the last wall-time and memory checks (on
            # leaving it) cover them too (riding review round 2, finding 6).
            text = json.dumps({"summary": tally.summary()}, ensure_ascii=False, indent=1)
            print(f"replay: {session.frames} of {len(frames)} frames judged (others masked or not 1280x720), "
                  f"peak RSS {session.peak_rss / 2 ** 20:.0f} MB", file=sys.stderr)
            print(text)
            text = None
    except replay.ReplayLimit as error:
        print(error, file=sys.stderr)
        return 2
    except Exception as error:  # noqa: BLE001 - the message may hold a path or OCR text: its type and the ordinal only
        where = f" at frame {current[0]}" if current[0] is not None else ""
        kind = getattr(error, "kind", None)  # probe.JudgeFailed only: the name of what the judge raised
        named = type(error).__name__ == "JudgeFailed" and isinstance(kind, str) and kind.isidentifier()
        what = f"{type(error).__name__} ({kind})" if named else type(error).__name__
        print(f"fresh check stopped{where}: {what} (message not shown)", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
