"""Walking risk 562 (the orchestrator 2026-12-14 18:33; walking lead 136's wait records): at night on dark ground the
ping's line reads with its wifi icon as one leading "@" (walk_contacts.PING_ICON) at [120,697,170,717], inside the
joystick's clearance; neither the corner's Latin-only rule nor the UID line's (550) took it, so the walker waited on
every such frame. For the joystick's disc only, the frame's one group wholly at PING_PLACE reading exactly
PING_ICON + PING_FORM is the HUD's own (walk_contacts.ping_icon_piece); anything else is judged as before, and a tap
target's guard (teleport.prompt_clear, the bell's disc in contacts_clear) never takes it."""
from __future__ import annotations

from pathlib import Path
import sys
from dataclasses import replace
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "agent"))

from android import account, move, teleport, walk_contacts, walk_wait_note  # noqa: E402
from android_test_support import hud  # noqa: E402

RECORDED = (120, 697, 170, 717)  # every recorded frame of 12-14's night waits: x0, y0, x1, y1
FORMS = ("@45ms", "@ 47m", "@123mm", "@9ms", "@1234mms", "＠４５ms")  # the last: full width, NFKC
REFUSED = ("#45ms", "@4lms", "@45ms1", "@@45ms", "@ms", "@45s", "@45ms跳", "Q@45ms", "@45ms@", "@星海", "2@45ms",
           "@45mmm", "@٤٥ms")  # Arabic-Indic digits stay non-ASCII after NFKC (「㊺」, 「①」 become ASCII digits)
# not the form; the UID line's rule (one stray) or the corner's takes them as before
NOT_THE_FORM = ("@", "@45", "45ms")


def setUpModule():
    hud.pixel_free_frames()


def obs(*fragments):
    return move.Observation(object(), "hud", 0.0, fragments=tuple(fragments))


class PingIconTests(unittest.TestCase):
    def test_the_recorded_group_with_the_icon_form_is_the_huds_own(self):
        self.assertEqual(walk_contacts.PING_PLACE, (110, 192, 700, 716))
        for text in FORMS:
            with self.subTest(text=text):
                self.assertTrue(walk_contacts.ping_icon_piece(RECORDED, text))
                self.assertFalse(move.icon_reading(RECORDED, text) or move.uid_line_piece(RECORDED, text))
                self.assertTrue(move.contacts_clear(obs((RECORDED, text))))
                self.assertTrue(move.contacts_clear(obs((RECORDED, text)), jump=True))
        self.assertTrue(move.contacts_clear(obs(((110, 700, 192, 716), "@45ms"))))  # the place's edges

    def test_before_the_rule_the_recorded_form_waited(self):
        self.assertFalse(walk_contacts.fragments_clear([(RECORDED, "@45ms")], [((212, 572), 131.4)]))

    def test_anything_else_there_is_judged_as_before(self):
        for text in REFUSED:
            with self.subTest(text=text):
                self.assertFalse(walk_contacts.ping_icon_piece(RECORDED, text))
                self.assertFalse(move.contacts_clear(obs((RECORDED, text))))
        for text in NOT_THE_FORM:
            with self.subTest(text=text):
                self.assertFalse(walk_contacts.ping_icon_piece(RECORDED, text))
                self.assertTrue(move.contacts_clear(obs((RECORDED, text))))

    def test_a_box_not_wholly_at_the_place_is_judged_as_before(self):
        for extent, text in (((120, 697, 230, 717), "@45ms 123"),  # a longer line whose left part has the form
                             ((120, 697, 230, 717), "@45ms"),  # past the place's right edge
                             ((100, 697, 170, 717), "@45ms"),  # left of it
                             ((120, 680, 170, 698), "@45ms"),  # centre above it
                             ((120, 712, 170, 726), "@45ms"),  # centre below it
                             ((109, 697, 170, 717), "@45ms"),  # one pixel left of the place
                             ((170, 697, 120, 717), "@45ms"),  # degenerate: x1 < x0
                             ((120, 717, 170, 697), "@45ms")):  # degenerate: y1 < y0
            with self.subTest(extent=extent, text=text):
                self.assertFalse(walk_contacts.ping_icon_piece(extent, text))
                self.assertFalse(move.contacts_clear(obs((extent, text))))

    def test_two_icon_form_groups_on_a_frame_wait(self):
        self.assertFalse(move.contacts_clear(obs((RECORDED, "@45ms"), ((130, 699, 180, 715), "@46ms"))))

    def test_another_group_by_the_joystick_still_waits(self):
        self.assertFalse(move.contacts_clear(obs((RECORDED, "@45ms"), ((150, 560, 180, 590), "确"))))
        self.assertTrue(move.contacts_clear(obs((RECORDED, "@45ms"), ((900, 100, 950, 120), "far"))))

    def test_a_tap_targets_guard_never_takes_it(self):
        disc = ((150, 707), 20)  # a target drawn over the ping's place
        self.assertFalse(walk_contacts.fragments_clear([(RECORDED, "@45ms")], [disc]))
        self.assertFalse(move.contacts_clear(obs((RECORDED, "@45ms")), bell=disc[0]))
        frame = SimpleNamespace(prompts=(), world_labels=(), world=(), fragments=((RECORDED, "@45ms"),))
        self.assertFalse(teleport.prompt_clear(frame, *disc, contact="bell"))

    def test_the_jump_keys_disc_never_takes_it(self):
        self.assertFalse(move.contacts_clear(obs((RECORDED, "@45ms"), ((930, 520, 990, 550), "确认")), jump=True))
        over = replace(move.DEFAULT_LAYOUT, jump=(145, 707))  # a layout with the jump key over the ping's place
        self.assertTrue(move.contacts_clear(obs((RECORDED, "@45ms")), layout=over))
        self.assertFalse(move.contacts_clear(obs((RECORDED, "@45ms")), jump=True, layout=over))

    def test_a_bell_press_judges_the_bells_disc_without_it(self):  # the orchestrator 12-14 18:56 (A)
        bell = move.RuntimeIo.BELL_POINT
        self.assertTrue(move.contacts_clear(obs((RECORDED, "@45ms")), bell=bell))  # only the ping by the stick: pressed
        for text in ("@45ms", "确"):  # beside the bell icon.s own box, in its disc, the ping.s form or not: not pressed
            with self.subTest(text=text):
                self.assertFalse(move.contacts_clear(obs((RECORDED, "@45ms"), ((652, 600, 690, 622), text)),
                                                     bell=bell))
        self.assertFalse(move.contacts_clear(obs((RECORDED, "@45ms"), ((150, 560, 180, 590), "确")), bell=bell))

    def test_the_account_reads_the_same_icon(self):
        self.assertIs(account.PING_ICON, walk_contacts.PING_ICON)
        self.assertEqual(account.PING_ICON, "@")

    def test_the_wait_note_says_whether_a_group_has_the_form_never_its_text(self):
        frame = SimpleNamespace(reason=move.JOYSTICK_TEXT, prompts=(), world_labels=(),
                                fragments=((RECORDED, "@45ms"), ((150, 560, 180, 590), "确")), frame=None)
        found = walk_wait_note.blocking(frame)
        self.assertEqual([entry["ping_icon_form"] for entry in found], [True, False])
        line = walk_wait_note.record(frame, move.JOYSTICK_TEXT, move.HUD_HIDDEN)
        for text in ("@", "45ms", "确"):
            self.assertNotIn(text, line)

    def test_mutations(self):  # structural (android_test_support.mutation): a missing target is an error
        from android_test_support.mutation import Mutation, load
        mutations = {
            "the allowance removed": (Mutation("fragments_clear", "if pings == [i]:\n    continue"),
                                      "test_the_recorded_group_with_the_icon_form_is_the_huds_own"),
            "one per frame -> any": (Mutation("fragments_clear", "pings == [i]", "i in pings"),
                                     "test_two_icon_form_groups_on_a_frame_wait"),
            "the flag ignored": (Mutation("fragments_clear", "ping_icon and ping_icon_piece(extent, text)",
                                          "ping_icon_piece(extent, text)"),
                                 "test_a_tap_targets_guard_never_takes_it"),
            "the taps' discs take it": (
                Mutation("contacts_clear", "fragments_clear(fragments, controls)",
                         "fragments_clear(fragments, controls, ping_icon=True)"),
                "test_a_tap_targets_guard_never_takes_it"),
            "wholly at the place -> its left edge only": (
                Mutation("ping_icon_piece", "extent[2] <= PING_PLACE[1]", "True"),
                "test_a_box_not_wholly_at_the_place_is_judged_as_before"),
            "the centre row": (
                Mutation("ping_icon_piece", "PING_PLACE[2] <= (extent[1] + extent[3]) / 2 <= PING_PLACE[3]", "True"),
                               "test_a_box_not_wholly_at_the_place_is_judged_as_before"),
            "the whole text -> a prefix": (Mutation("ping_icon_piece", "PING_FORM.fullmatch", "PING_FORM.match"),
                                           "test_anything_else_there_is_judged_as_before"),
            "the icon": (Mutation("ping_icon_piece", "not normal.startswith(PING_ICON)", "False"),
                         "test_anything_else_there_is_judged_as_before"),
            "ASCII only": (Mutation("ping_icon_piece", "not normal.isascii()", "False"),
                           "test_anything_else_there_is_judged_as_before"),
            "the left edge": (Mutation("ping_icon_piece", "extent[0] >= PING_PLACE[0]", "True"),
                              "test_a_box_not_wholly_at_the_place_is_judged_as_before"),
            "degenerate boxes": (Mutation("ping_icon_piece", "extent[0] < extent[2]", "True"),
                                 "test_a_box_not_wholly_at_the_place_is_judged_as_before"),
            "the jump key's disc takes it": (
                Mutation("contacts_clear", "fragments_clear(fragments, controls)", "True"),
                "test_the_jump_keys_disc_never_takes_it"),
        }
        global move, walk_contacts
        original, contacts = move, walk_contacts
        try:
            for name, (mutation, method) in mutations.items():
                walk_contacts = load("walk_contacts", "android.walk_contacts", mutation)
                move = load("move", "move_mutant_562")
                result = unittest.TestResult()
                PingIconTests(method).run(result)
                self.assertTrue(result.failures and not result.errors,
                                f"{name}: {method} did not fail by an assertion ({len(result.errors)} errors)")
        finally:
            move, walk_contacts = original, contacts
            sys.modules["android.walk_contacts"] = contacts
            sys.modules.pop("move_mutant_562", None)


if __name__ == "__main__":
    unittest.main()
