"""Literal check (experimental): refuse a query whose literals carry sensitive data.

An allowed query can still smuggle a secret in a literal (``WHERE name = '000-12-3456'``): the
value then reaches the database and its query log through the tool arguments. This rule checks
every string and number literal of the parsed tree against the value patterns of the selected
sensitive data classes (``classes.literal_class``) and against values the application declares
sensitive, in the policy or in the trusted context, never from the model. ``LIMIT``, ``OFFSET``
and ``FETCH`` counts are not checked.

Nothing here ever puts a literal in a message: a violation names only the class.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from typing import Any

from sqlglot import exp

from sqlguardllm._compiled import LiteralCheck
from sqlguardllm.classes import LITERAL_CLASSES, literal_class
from sqlguardllm.messages import violation
from sqlguardllm.result import PolicyError, Violation, ViolationCode
from sqlguardllm.rules.row_filters import _MISSING, _resolve

MIN_VALUE_LENGTH = 4  # a shorter declared value would refuse almost every query
EXPLICIT = "a value the application declared sensitive"
_KEYS = frozenset({"classes", "values", "context_keys"})
_LITERAL_NODES = (exp.Literal, exp.HexString, exp.National, exp.RawString, exp.ByteString)
_COUNTS = (exp.Limit, exp.Offset, exp.Fetch)
_NON_DIGITS = re.compile(r"\D")


def parse_literal_check(raw: Mapping[str, Any]) -> LiteralCheck:
    """Validate the ``literal_check`` section of a policy; raises PolicyError when it is bad."""
    if not isinstance(raw, Mapping):
        raise PolicyError("literal_check must be a mapping with classes, values or context_keys")
    unknown = sorted(set(raw) - _KEYS)
    if unknown:
        raise PolicyError(f"unknown literal_check keys: {', '.join(unknown)}")
    lists: dict[str, tuple[str, ...]] = {}
    for key in sorted(_KEYS):
        value = raw.get(key, ())
        if isinstance(value, str) or not isinstance(value, Collection):
            raise PolicyError(f"literal_check.{key} must be a list of strings")
        items = tuple(value)
        if not all(isinstance(item, str) and item.strip() for item in items):
            raise PolicyError(f"literal_check.{key} must contain non-empty strings")
        lists[key] = items
    bad = sorted(set(lists["classes"]) - set(LITERAL_CLASSES))
    if bad:
        raise PolicyError(
            f"literal_check.classes has unknown classes: {', '.join(bad)}; "
            f"use {', '.join(LITERAL_CLASSES)}"
        )
    if any(len(value.strip()) < MIN_VALUE_LENGTH for value in lists["values"]):
        raise PolicyError(f"literal_check.values must have at least {MIN_VALUE_LENGTH} characters")
    if not any(lists.values()):
        raise PolicyError("literal_check needs classes, values or context_keys")
    return LiteralCheck(
        classes=frozenset(lists["classes"]),
        values=tuple(sorted({value.strip() for value in lists["values"]})),
        context_keys=tuple(sorted(set(lists["context_keys"]))),
    )


def _texts(node: exp.Expression) -> list[str]:
    """The text(s) a literal node can stand for: its value, and the decoded form of hex."""
    value = node.name if isinstance(node, exp.Literal) else str(node.this)
    if isinstance(node, exp.HexString):
        try:
            return [value, bytes.fromhex(value if len(value) % 2 == 0 else "0" + value).decode()]
        except (ValueError, UnicodeDecodeError):
            return [value, str(int(value, 16))] if value else [value]
    return [value]


def _context_values(check: LiteralCheck, context: Mapping[str, Any] | None) -> list[str]:
    found: list[str] = []
    for path in check.context_keys:
        value = _resolve(context if context is not None else {}, path)
        if value is _MISSING:
            continue
        items = value if isinstance(value, list | tuple | set | frozenset) else [value]
        found += [
            str(item).strip() for item in items if item is not None and not isinstance(item, bool)
        ]
    return [item for item in found if len(item) >= MIN_VALUE_LENGTH]


def _same(value: str, text: str) -> bool:
    if value.casefold() in text.casefold():
        return True
    digits = _NON_DIGITS.sub("", value)
    # A declared number written with other separators in the query: compare the digits.
    return (
        len(digits) >= 6 and len(digits) * 2 >= len(value) and digits == _NON_DIGITS.sub("", text)
    )


def check_literals(
    root: exp.Expression,
    check: LiteralCheck,
    context: Mapping[str, Any] | None,
    language: str,
) -> list[Violation]:
    """One ``sensitive_literal`` violation per class (or one for declared values) found."""
    declared = [*check.values, *_context_values(check, context)]
    details: list[str] = []
    for node in root.find_all(*_LITERAL_NODES):
        if node.find_ancestor(*_COUNTS) is not None:
            continue
        for text in _texts(node):
            name = literal_class(text, check.classes) if check.classes else None
            if name is None and any(_same(value, text) for value in declared):
                name = EXPLICIT
            if name is not None and name not in details:
                details.append(name)
    return [violation(ViolationCode.SENSITIVE_LITERAL, detail, language) for detail in details]
