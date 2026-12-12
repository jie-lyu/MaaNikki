"""Structural mutations for the tests that prove a check is needed (refactor, replacing source-text substitution).

A Mutation names the function (or class) it lives in and the expression or statement it changes, written as source
but matched by its AST: formatting, line breaks and comments around it do not matter, a change to the node itself
does. It must match exactly one node there; otherwise, or when the change would leave the module unchanged, building
the mutant raises MutationTargetError, so a mutation never silently applies nothing (the test errors). No device, no
input: the mutant is the module's own source, parsed, changed and executed under another name."""
from __future__ import annotations

import ast
import copy
from dataclasses import dataclass
from pathlib import Path
import sys
import types

ANDROID = Path(__file__).resolve().parents[2] / "agent" / "android"


class MutationTargetError(LookupError):
    """A mutation's function or node is missing or ambiguous, or the mutation changes nothing."""


@dataclass(frozen=True)
class Mutation:
    """``where``: the qualified name of the function or class searched ("Walker._steerable"; "" for the module's own
    statements only); a definition nested in it is not searched (name it instead). ``old``: one expression or one
    statement. ``new``: its replacement, of the same kind; None drops it (an operand of an ``and``/``or``, or a
    statement)."""
    where: str
    old: str
    new: str | None = None


def _parse(text):
    """``(node, is_expression)`` for one expression or one statement written as source."""
    try:
        return ast.parse(text.strip(), mode="eval").body, True
    except SyntaxError:
        body = ast.parse(text.strip()).body
        if len(body) != 1:
            raise MutationTargetError(f"not one statement: {text!r}") from None
        return body[0], False


DEFINITIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)


def _scope(tree, where):
    """The definition ``where`` names (its own body is searched, never a definition nested in it), or the module."""
    if not where:
        return tree
    nodes = [tree]
    for name in where.split("."):
        found = [child for node in nodes for child in ast.iter_child_nodes(node)
                 if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and child.name == name]
        if len(found) != 1:
            raise MutationTargetError(f"{where}: {len(found)} definitions named {name!r}")
        nodes = found
    return nodes[0]


def _walk(scope, nested=False):
    """Every (parent, field, index, node) under ``scope``; a definition nested in it (function, class, lambda) is
    neither yielded nor entered unless ``nested`` (GPT round 1: a nested function's lone match must not stand in for
    the check the mutation names); of the named definition itself only its body (not its decorators, defaults,
    annotations or bases: the follow-up review)."""
    stack = [scope]
    while stack:
        parent = stack.pop()
        fields = [("body", parent.body)] if parent is scope and not nested else ast.iter_fields(parent)
        for field, value in fields:
            children = value if isinstance(value, list) else [value]
            for index, child in enumerate(children):
                if not isinstance(child, ast.AST):
                    continue
                if not nested and isinstance(child, DEFINITIONS):
                    continue
                yield parent, field, index if isinstance(value, list) else None, child
                stack.append(child)


def apply(tree: ast.Module, mutation: Mutation) -> ast.Module:
    """A changed copy of ``tree``; MutationTargetError unless exactly one node matches and the copy differs."""
    tree = copy.deepcopy(tree)
    scope = _scope(tree, mutation.where)
    old, expression = _parse(mutation.old)
    key = ast.dump(old)
    kind = ast.expr if expression else ast.stmt
    if mutation.new is None and expression:  # an operand dropped from its and/or
        hits = [(parent, index) for parent, field, index, node in _walk(scope)
                if isinstance(parent, ast.BoolOp) and field == "values" and ast.dump(node) == key]
    else:
        hits = [(parent, field, index) for parent, field, index, node in _walk(scope)
                if isinstance(node, kind) and ast.dump(node) == key]
    if len(hits) != 1:
        raise MutationTargetError(f"{mutation.where or 'module'}: {len(hits)} matches for {mutation.old!r}")
    before = ast.dump(tree)
    if mutation.new is None and expression:
        parent, index = hits[0]
        del parent.values[index]
        if len(parent.values) == 1:
            _swap(tree, parent, parent.values[0])
    else:
        parent, field, index = hits[0]
        if expression:
            new, is_expression = _parse(mutation.new)
            if not is_expression:
                raise MutationTargetError(f"{mutation.new!r} replaces an expression: not an expression")
            replacement = [new]
        else:
            replacement = ast.parse(mutation.new.strip()).body if mutation.new else []
        if index is None:
            if len(replacement) != 1:
                raise MutationTargetError(f"{mutation.old!r} sits in a single-node field")
            setattr(parent, field, replacement[0])
        else:
            body = getattr(parent, field)
            body[index:index + 1] = replacement
            if not body:
                body.append(ast.Pass())
    if ast.dump(tree) == before:
        raise MutationTargetError(f"{mutation.where or 'module'}: {mutation.old!r} -> {mutation.new!r} changes nothing")
    return ast.fix_missing_locations(tree)


def _swap(tree, old, new):
    for parent, field, index, node in _walk(tree, True):
        if node is old:
            if index is None:
                setattr(parent, field, new)
            else:
                getattr(parent, field)[index] = new
            return
    raise MutationTargetError("the operand's expression vanished")  # cannot happen: it was just found


def source_tree(file: str) -> ast.Module:
    """agent/android/<file>.py parsed (CRLF checkouts read the same)."""
    return ast.parse((ANDROID / f"{file}.py").read_bytes().decode("utf-8").replace("\r\n", "\n"))


def load(file: str, name: str, *mutations: Mutation) -> types.ModuleType:
    """agent/android/<file>.py with ``mutations`` applied, executed as module ``name`` (put in sys.modules first:
    dataclasses look their module up); the caller removes or restores sys.modules[name]."""
    tree = source_tree(file)
    for mutation in mutations:
        tree = apply(tree, mutation)
    module = sys.modules[name] = types.ModuleType(name)
    exec(compile(tree, f"{name}.py", "exec"), module.__dict__)
    return module
