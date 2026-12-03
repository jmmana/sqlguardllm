"""Sensitive data classes: say once what a kind of data is, enforce it on every column of it.

Experimental: not covered by the 1.x stability guarantee (see docs/STABILITY.md); it may
change in a minor release.

A policy lists the classes (``email``, ``national_id``...) with an action each (``hide`` or
``mask``), then which columns belong to which class. The classes compile into the same
``hidden_columns`` and ``masked_columns`` the guard has always enforced, so there is no second
code path: an explicit entry in either of those wins over its class, and everything the guard
does to a hidden or masked column (aliases, functions, casts, subqueries) applies unchanged.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from sqlguardllm.result import PolicyError

if TYPE_CHECKING:
    from sqlguardllm.policy import Policy

ACTIONS = ("hide", "mask")
DEFAULT_STRATEGY = "redact"
_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")

#: Classes ``classify`` proposes, with the action each gets by default.
DEFAULT_CLASSES: Mapping[str, Mapping[str, str]] = MappingProxyType(
    {
        "email": {"action": "mask", "strategy": "partial"},
        "phone": {"action": "mask", "strategy": "partial"},
        "national_id": {"action": "hide"},
        "card_number": {"action": "hide"},
        "bank_account": {"action": "hide"},
        "credential": {"action": "hide"},
    }
)

#: Words that name each class, matched on the words of a column name (``user_email`` -> email).
NAME_WORDS: Mapping[str, frozenset[str]] = MappingProxyType(
    {
        "email": frozenset({"email", "correo", "mail"}),
        "phone": frozenset(
            {"phone", "telephone", "telefono", "teléfono", "mobile", "celular", "movil", "móvil"}
        ),
        "national_id": frozenset(
            {"ssn", "curp", "rfc", "nss", "dni", "nit", "nif", "cedula", "cédula", "passport"}
        ),
        "card_number": frozenset({"card", "cardnumber", "cvv", "cvc", "pan", "creditcard"}),
        "bank_account": frozenset({"clabe", "iban", "swift", "bban", "accountnumber"}),
        "credential": frozenset(
            {"password", "passwd", "contrasena", "contraseña", "token", "secret", "apikey"}
        ),
    }
)
_METADATA_WORDS = frozenset(
    {"verified", "confirmed", "type", "kind", "brand", "status", "count", "at", "date", "enabled"}
)


@dataclass(frozen=True)
class DataClass:
    """What happens to the columns of one class."""

    action: str
    strategy: str | None = None


def parse_classes(raw: Mapping[str, Any] | None) -> Mapping[str, DataClass]:
    """Validate the ``data_classes`` section of a policy."""
    from sqlguardllm.policy import MASK_STRATEGIES  # noqa: PLC0415 - policy imports this module

    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        raise PolicyError("data_classes must map class names to {action: hide|mask}")
    classes: dict[str, DataClass] = {}
    for name, spec in raw.items():
        if not isinstance(name, str) or not _NAME.match(name):
            raise PolicyError(f"invalid data class name: {name!r}")
        if not isinstance(spec, Mapping) or set(spec) - {"action", "strategy"}:
            raise PolicyError(f"data_classes[{name!r}] takes only action and strategy")
        action = spec.get("action")
        if action not in ACTIONS:
            raise PolicyError(f"data_classes[{name!r}].action must be one of {', '.join(ACTIONS)}")
        strategy = spec.get("strategy")
        if action == "hide" and strategy is not None:
            raise PolicyError(f"data_classes[{name!r}]: a hidden class takes no strategy")
        if action == "mask":
            strategy = DEFAULT_STRATEGY if strategy is None else strategy
            if strategy not in MASK_STRATEGIES:
                raise PolicyError(
                    f"data_classes[{name!r}].strategy must be one of {', '.join(MASK_STRATEGIES)}"
                )
        classes[name] = DataClass(action, strategy)
    return classes


def _entry_map(raw: Any, field: str) -> Mapping[str, str]:
    if raw is None:
        return {}
    if not isinstance(raw, Mapping) or not all(
        isinstance(k, str) and isinstance(v, str) and v.strip() for k, v in raw.items()
    ):
        raise PolicyError(f"{field} must map table.column to a non-empty string")
    return raw


def validate(policy: Policy) -> tuple[Mapping[str, Any], Mapping[str, str], Mapping[str, str]]:
    """Check the three sections together. Returns them frozen, ready to store on the policy."""
    classes = parse_classes(policy.data_classes)
    columns = _entry_map(policy.column_classes, "column_classes")
    reasons = _entry_map(policy.not_sensitive, "not_sensitive")
    for entry, name in columns.items():
        if name not in classes:
            raise PolicyError(f"column_classes[{entry!r}] uses the undefined class {name!r}")
        if "." not in entry:
            raise PolicyError(f"column_classes keys must be table.column, got {entry!r}")
    for entry in reasons:
        if "." not in entry:
            raise PolicyError(f"not_sensitive keys must be table.column, got {entry!r}")
    both = sorted({k.lower() for k in columns} & {k.lower() for k in reasons})
    if both:
        raise PolicyError(f"a column can't be both classified and not_sensitive: {', '.join(both)}")
    raw = {} if policy.data_classes is None else dict(policy.data_classes)
    return (
        MappingProxyType(raw),
        MappingProxyType(dict(columns)),
        MappingProxyType(dict(reasons)),
    )


def effective_columns(policy: Policy) -> tuple[frozenset[str], dict[str, str]]:
    """``hidden_columns`` and ``masked_columns`` with the classes applied.

    An entry written in ``hidden_columns`` or ``masked_columns`` wins over the class of the same
    column. Entries stay ``table.column`` strings; the guard parses them as it always has.
    """
    classes = parse_classes(policy.data_classes)
    hidden = set(policy.hidden_columns)
    masked = dict(policy.masked_columns)
    explicit = {e.lower() for e in hidden} | {e.lower() for e in masked}
    for entry, name in (policy.column_classes or {}).items():
        if entry.lower() in explicit:
            continue
        data_class = classes[name]
        if data_class.action == "hide":
            hidden.add(entry)
        else:
            masked[entry] = data_class.strategy or DEFAULT_STRATEGY
    return frozenset(hidden), masked


def class_of_name(column: str) -> str | None:
    """The class a column name points to (``user_email`` -> ``email``), or ``None``.

    Names only: nothing is read from the data. A trailing word that describes the data instead
    of holding it (``email_verified``, ``card_type``) is not a match.
    """
    from sqlguardllm.lint import _words  # noqa: PLC0415 - lint imports the policy module

    words = _words(column)
    if len(words) > 1 and words[-1] in _METADATA_WORDS:
        return None
    joined = "".join(words)
    for name, vocabulary in NAME_WORDS.items():
        if any(word in vocabulary for word in words) or joined in vocabulary:
            return name
        if any(
            "".join(words[i:j]) in vocabulary
            for i in range(len(words))
            for j in range(i + 2, len(words) + 1)
        ):
            return name
    return None


def proposal(
    schema: Mapping[str, tuple[str, ...]], policy: Policy | None = None
) -> dict[str, dict[str, Any]]:
    """Which ``column_classes`` to add for the columns whose names point to a class.

    Columns a policy already hides, masks, classifies or cleared with ``not_sensitive`` are
    left out. Names only: it never reads a value, so a column it misses stays unprotected and a
    column it flags may be a false positive. The result is a patch for a person to review.
    """
    decided: set[str] = set()
    if policy is not None:
        for source in (
            policy.hidden_columns,
            policy.masked_columns,
            policy.column_classes or {},
            policy.not_sensitive or {},
        ):
            decided |= {entry.lower() for entry in source}
    columns: dict[str, str] = {}
    for table, names in sorted(schema.items()):
        for name in names:
            entry = f"{table}.{name}"
            found = class_of_name(name)
            if found is not None and entry.lower() not in decided:
                columns[entry] = found
    used = sorted(set(columns.values()))
    return {
        "data_classes": {name: dict(DEFAULT_CLASSES[name]) for name in used},
        "column_classes": columns,
    }


def _key(text: str) -> str:
    import json  # noqa: PLC0415

    return text if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.]*", text) else json.dumps(text)


def to_yaml(patch: Mapping[str, Mapping[str, Any]]) -> str:
    """The proposal as YAML, with no dependency on a YAML library."""
    lines = [
        "# Proposed from column NAMES only: review before use. Nothing was read from the data."
    ]
    classes = patch["data_classes"]
    if not classes:
        return "\n".join([*lines, "# No column name points to a sensitive class.", ""])
    lines.append("data_classes:")
    for name, spec in classes.items():
        inner = ", ".join(f"{k}: {v}" for k, v in spec.items())
        lines.append(f"  {name}: {{{inner}}}")
    lines.append("column_classes:")
    lines += [f"  {_key(entry)}: {name}" for entry, name in patch["column_classes"].items()]
    return "\n".join([*lines, ""])
