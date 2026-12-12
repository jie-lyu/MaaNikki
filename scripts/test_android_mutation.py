"""The structural mutations' helper (scripts/android_test_support/mutation.py): a mutation is found by its function
and its node's shape (formatting and comments ignored), and a missing, ambiguous or no-op target is an error, never
a mutation that silently applies nothing: python/python.exe -B scripts/test_android_mutation.py. No device."""
from __future__ import annotations

import ast
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "agent"))

from android_test_support.mutation import Mutation, MutationTargetError, apply, load  # noqa: E402

SOURCE = '''
LIMIT = 3  # a comment


def check(a, b, text):
    if a or b or len(text) > LIMIT:  # risk 0
        return False
    if not text:
        return False
    return (a
            and b)


class Box:
    def check(self, a):
        return a or LIMIT


def outer(frame):
    def size(frame):
        return 0 if frame is None else len(frame)
    return size(frame) or (lambda: frame == 0)()



frame = None  # the default below is evaluated when the fixture runs


def guarded(frame, empty=frame is None):
    return None is frame
'''


def run(tree, *args):
    namespace = {}
    exec(compile(tree, "mutant.py", "exec"), namespace)
    return namespace["check"](*args)


class Found(unittest.TestCase):
    def setUp(self):
        self.tree = ast.parse(SOURCE)

    def test_an_operand_is_dropped_and_comments_and_line_breaks_do_not_matter(self):
        self.assertFalse(run(self.tree, False, False, "long text"))
        tree = apply(self.tree, Mutation("check", "len(text) > LIMIT"))
        self.assertEqual(ast.unparse(tree.body[1].body[0].test), "a or b")
        self.assertEqual(run(tree, False, False, "long text"), False)  # falls through to (a and b)
        tree = apply(self.tree, Mutation("check", "a and b", "True"))  # the wrapped return, found by its shape
        self.assertTrue(run(tree, False, False, "x"))

    def test_a_two_operand_condition_becomes_the_other_operand(self):
        tree = apply(self.tree, Mutation("Box.check", "LIMIT"))
        self.assertEqual(ast.unparse(tree.body[2].body[0].body[0]), "return a")

    def test_statements_are_replaced_or_removed(self):
        tree = apply(self.tree, Mutation("check", "if not text:\n    return False"))
        self.assertEqual(len(tree.body[1].body), 2)
        tree = apply(self.tree, Mutation("", "LIMIT = 3", "LIMIT = 30"))
        self.assertEqual(ast.unparse(tree.body[0]), "LIMIT = 30")

    def test_the_same_shape_elsewhere_is_out_of_scope(self):
        apply(self.tree, Mutation("Box.check", "a"))  # Box.check's operand, not check's
        with self.assertRaises(MutationTargetError):
            apply(self.tree, Mutation("", "a"))  # the module's own statements only

    def test_the_tree_given_is_never_changed(self):
        before = ast.dump(self.tree)
        apply(self.tree, Mutation("check", "len(text) > LIMIT"))
        self.assertEqual(ast.dump(self.tree), before)


class Loud(unittest.TestCase):
    def setUp(self):
        self.tree = ast.parse(SOURCE)

    def test_a_missing_or_ambiguous_target_is_an_error(self):
        for mutation in (Mutation("nowhere", "a"),  # no such function
                         Mutation("check", "c"),  # no such operand
                         Mutation("check", "a"),  # an operand of two and/or's
                         Mutation("check", "len(text) > 4", "False"),  # no such node (the constant differs)
                         Mutation("check", "return False"),  # two statements match
                         Mutation("check", "text"),  # no and/or has it as an operand
                         Mutation("check", "a and b", "x = 1")):  # an expression replaced by a statement
            with self.subTest(mutation=mutation), self.assertRaises(MutationTargetError):
                apply(self.tree, mutation)

    def test_a_match_only_inside_a_nested_definition_is_an_error(self):
        # GPT round 1: the lone `frame is None` of a nested helper must not stand in for the named function's check
        # the follow-up review: one match each (the helper, the lambda, the default), so an error here means 0 matches
        for mutation in (Mutation("outer", "frame is None", "False"), Mutation("outer", "frame == 0", "False"),
                         Mutation("guarded", "frame is None", "False"), Mutation("", "len(text) > LIMIT", "False")):
            with self.subTest(mutation=mutation), self.assertRaisesRegex(MutationTargetError, " 0 matches "):
                apply(self.tree, mutation)
        tree = apply(self.tree, Mutation("outer.size", "frame is None", "False"))  # named: found
        self.assertEqual(ast.unparse(tree.body[3].body[0].body[0]), "return 0 if False else len(frame)")

    def test_a_change_to_the_same_shape_is_an_error(self):
        with self.assertRaises(MutationTargetError):
            apply(self.tree, Mutation("", "LIMIT = 3", "LIMIT = 3  # another comment"))

    def test_the_real_modules_load_and_a_moved_target_errors(self):
        try:
            module = load("walk_limits", "walk_limits_mutant", Mutation(
                "WalkLimits.float_cap", "min(self.float_max_hold_s, product)", "self.float_max_hold_s"))
            self.assertEqual(module.WalkLimits(3.5).float_cap(3.0), 3.5)
            with self.assertRaises(MutationTargetError):
                load("walk_limits", "walk_limits_mutant", Mutation("WalkLimits.float_cap", "max(1, product)", "2"))
        finally:
            sys.modules.pop("walk_limits_mutant", None)


if __name__ == "__main__":
    unittest.main()
