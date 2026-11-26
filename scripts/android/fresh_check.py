"""Check freshly captured device frames against what the Android code knows about the open-world HUD; not part of the
offline suite. No device, no input: it reads saved frames only.

    python -I -X utf8 scripts/android/fresh_check.py DIR [--label TEXT ...] [--max-frames N] [--max-seconds S]
        [--max-rss-mb MB]

DIR: a folder of 1280x720 PNG/JPG frames (e.g. ones probe.py's read-only ``capture`` saved), searched recursively;
frames whose UID corner is masked (diagnostic images) are skipped. A thin wrapper: every rule below is the existing
function the tasks call, nothing is re-implemented. Per frame (one JSON line):
  - screen: host.android.actions.read_screen; on the HUD, host.android.move.classify (the walker's class and reason);
  - labels: the shortcut labels the full-frame OCR pass read in place (move.read_rows; MIN_LABELS needed), the ones
    not read, and every OCR row in the label band at the top (y 40-110, any x, any score) with its text and box: the
    label row is game UI, and this is what a new label set is derived from;
  - outside: OCR rows outside the HUD's text regions (overlay text that refuses the frame), text scrubbed
    (host.android.account.scrub) and never from the UID corner; misread block count; prompt column (prompt_verdict,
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
Then a summary: screen and walker classes, refusal reasons with counts, how often each known label was read in place,
the distinct label-band texts, how many frames the account reader identified and how many distinct accounts they name
("account 1", ...: counts only), and how many consecutive HUD frame pairs agree (identify reads two).

One recognizer for the whole run through scripts/android/replay.py (its frame, wall-time and memory limits; defaults
here 60 frames, 300 s). Run it in the foreground and never two at once.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import types
import unicodedata

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts" / "android"))

LABEL_BAND_Y = (40, 110)  # OCR rows centred in this band (any x) are printed: the label row, derived from frames


def _centre_y(box) -> float:
    return box[1] + box[3] / 2


def _overlaps(box, area) -> bool:
    x, y, w, h = box
    return x < area[2] and area[0] < x + w and y < area[3] and area[1] < y + h


def uid_slot(raw):
    """Every OCR row touching the UID corner (move.HUD_REGIONS' uid area): box, digit count, slot checks; no text."""
    from host.android import account, move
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
    account.read_uid's (digits or None, reason). The digits never enter the report."""
    from host.android import account, actions, move, pages, teleport
    from host.android.crystal_route import BELL_POINT
    from host.android.minimap import MinimapReader
    screen = actions.read_screen(recognize)
    report = {"screen": screen.kind, "screen_reason": screen.reason}
    if screen.kind == "page":
        report["title"] = account.scrub(screen.title)
    if screen.kind != "hud":
        return report, None
    seen = {}

    def kept(node, override=None):  # the walker's full-frame pass, run once and reused below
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
        "band_rows": [[account.scrub(text), box] for text, box in rows.raw
                      if LABEL_BAND_Y[0] <= _centre_y(box) <= LABEL_BAND_Y[1]],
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
                         "name_only": verdict.name_only}
    report["minimap_chevron_at_pivot"] = MinimapReader.present(image)
    rules = {}
    for context, map_id, unknown_ok in (("open_map", None, True), ("starsea", "starsea", False),
                                        ("other_map", "miraland", False)):
        outcome, reason, _shape = move.first_frame_rule(obs, MinimapReader, map_id, map_unknown_ok=unknown_ok)
        rules[context] = [outcome, reason]
    report["first_frame_rule"] = rules
    report["clear"] = {
        "joystick": move.contacts_clear(obs), "jump": move.contacts_clear(obs, jump=True),
        "bell_walk": move.contacts_clear(obs, bell=move.RuntimeIo.BELL_POINT),
        "minimap_tap": teleport.prompt_clear(obs, *teleport.minimap_disc()),
        "bell_tap": teleport.prompt_clear(obs, BELL_POINT, move.BELL_RADIUS_PX, contact="bell"),
    }
    report["uid_slot"] = uid_slot(rows.raw)
    digits, reason = account.read_uid(screen, kept)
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
    return report, (digits, reason)


def tally(values) -> dict:
    """{value: count}, most frequent first."""
    return dict(sorted(((v, values.count(v)) for v in set(values)), key=lambda kv: -kv[1]))


def summarise(reports, readings) -> dict:
    """Counts over the run; the account part through account_frames.summarise (counts only, no UID, no key)."""
    from account_frames import summarise as accounts
    from host.android import move
    hud = [r for r in reports if "walker" in r]
    band = [text for r in hud for text, _box in r["labels"]["band_rows"]]
    keyed = [None if reading is None or reading[0] is None else reading[0] for reading in readings]
    pairs = sum(1 for a, b in zip(keyed, keyed[1:]) if a is not None and a == b)
    return {
        "frames": len(reports),
        "screens": tally([r["screen"] for r in reports]),
        "walker": tally([r["walker"]["kind"] for r in hud]),
        "walker_reasons": tally([r["walker"]["reason"] for r in hud if r["walker"]["reason"]]),
        "first_frame_rule": {context: tally([" ".join(filter(None, r["first_frame_rule"][context])) for r in hud])
                             for context in ("open_map", "starsea", "other_map")},
        "label_read_in_place": {label: sum(label in r["labels"]["read_in_place"] for r in hud)
                                for label, _x in move.LABEL_CENTRES},
        "label_band_texts": tally(band),
        "shortcut_found": {label: sum(r["shortcuts"].get(label) is not None for r in hud)
                           for label in (hud[0]["shortcuts"] if hud else {})},
        "account": accounts(readings),
        "consecutive_pairs_agreeing": pairs,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("dir")
    parser.add_argument("--label", action="append", default=[], help="another shortcut label to locate")
    import replay
    replay.add_arguments(parser)
    parser.set_defaults(max_frames=60, max_seconds=300.0)
    args = parser.parse_args()
    folder = Path(args.dir)
    if not folder.is_dir():
        print(f"no such folder: {folder}", file=sys.stderr)
        return 2
    from account_frames import unmasked
    reports, readings = [], []

    def judge_frame(recognizer, path, image):
        return recognizer.on_one_frame(lambda recognize: judge(recognize, image, args.label))

    try:
        with replay.Replay(limits=replay.limits_from(args)) as session:
            frames = session.guard.collect(p for p in folder.rglob("*")
                                           if p.suffix.lower() in (".png", ".jpg") and p.is_file())
            for path, (report, reading) in session.run(frames, judge_frame, accept=unmasked):
                reports.append(report)
                readings.append(reading)
                print(json.dumps({"frame": str(path.relative_to(folder)), **report}, ensure_ascii=False), flush=True)
            print(f"replay: {session.frames} of {len(frames)} frames judged (others masked or not 1280x720), "
                  f"peak RSS {session.peak_rss / 2 ** 20:.0f} MB", file=sys.stderr)
    except replay.ReplayLimit as error:
        print(error, file=sys.stderr)
        return 2
    print(json.dumps({"summary": summarise(reports, readings)}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
