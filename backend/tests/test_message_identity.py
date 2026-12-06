"""Messages that are later matched by prefix must still be produced verbatim.

Some state is cleared by matching stored status text, e.g.
``error_text LIKE 'Temporary Bybit error;%'`` or ``str(exc).startswith(...)``.
If a producing message is reworded, the match silently stops working. This test
scans the backend source statically (no database or exchange needed) and checks
that every such prefix is produced by at least one message literal.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

SOURCE = Path(__file__).resolve().parents[1] / "src" / "coinhelm"
LIKE = re.compile(r"LIKE\s+'((?:[^']|'')*?)%+'")


def _parts(node: ast.AST) -> list[tuple[str, str]] | None:
    """A string literal as literal/expression parts; None for non-strings."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [("lit", node.value)]
    if isinstance(node, ast.JoinedStr):
        return [("lit", item.value) if isinstance(item, ast.Constant) else ("expr", "") for item in node.values]
    return None


def _can_start_with(parts: list[tuple[str, str]], prefix: str) -> bool:
    """True if some rendering of ``parts`` starts with ``prefix``."""
    if not prefix:
        return True
    if not parts:
        return False
    kind, text = parts[0]
    if kind == "lit":
        if len(prefix) <= len(text):
            return text.startswith(prefix)
        return prefix.startswith(text) and _can_start_with(parts[1:], prefix[len(text):])
    # An interpolated value is assumed to be a single word (an exchange or symbol
    # name); otherwise any f-string starting with a value would match everything.
    word = re.match(r"[A-Za-z0-9_.-]*", prefix).end()
    return any(_can_start_with(parts[1:], prefix[cut:]) for cut in range(1, word + 1))


def _scan():
    producers, consumers = [], []
    for path in sorted(SOURCE.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        nested = {id(child) for node in ast.walk(tree) if isinstance(node, ast.JoinedStr) for child in node.values}
        for node in ast.walk(tree):
            if id(node) in nested:
                continue
            parts = _parts(node)
            if parts is not None:
                text = "".join(value for kind, value in parts if kind == "lit")
                for match in LIKE.finditer(text):
                    consumers.append((f"{path.name}:{node.lineno}", match.group(1).replace("''", "'")))
                if "LIKE" not in text:
                    producers.append(parts)
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "startswith" and node.args
                    and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)
                    and " " in node.args[0].value):
                consumers.append((f"{path.name}:{node.lineno}", node.args[0].value))
    return producers, consumers


PRODUCERS, CONSUMERS = _scan()


def test_prefix_matches_are_found():
    assert len(CONSUMERS) >= 5


@pytest.mark.parametrize("where,prefix", CONSUMERS, ids=[where for where, _ in CONSUMERS])
def test_every_matched_prefix_is_produced(where, prefix):
    producers = [parts for parts in PRODUCERS if parts != [("lit", prefix)]]
    assert any(_can_start_with(parts, prefix) for parts in producers), (
        f"{where}: no message literal starts with {prefix!r}")
