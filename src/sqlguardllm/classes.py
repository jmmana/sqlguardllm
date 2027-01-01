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
from collections.abc import Callable, Collection, Mapping, Sequence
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
        "email": frozenset({"email", "correo", "mail", "mails"}),
        "phone": frozenset(
            {"phone", "telephone", "telefono", "teléfono", "mobile", "celular", "movil", "móvil"}
        ),
        "national_id": frozenset(
            {
                "ssn",
                "curp",
                "rfc",
                "nss",
                "dni",
                "nit",
                "nif",
                "cedula",
                "cédula",
                "passport",
                "pasaporte",
                "ine",
                "imss",
            }
        ),
        "card_number": frozenset(
            {"card", "cardnumber", "cvv", "cvc", "pan", "creditcard", "tarjeta", "tarjetas"}
        ),
        "bank_account": frozenset(
            {"clabe", "iban", "swift", "bban", "accountnumber", "numerocuenta", "cuentabancaria"}
        ),
        "credential": frozenset(
            {"password", "passwd", "contrasena", "contraseña", "token", "secret", "apikey"}
        ),
    }
)
_METADATA_WORDS = frozenset(
    {
        "verified",
        "confirmed",
        "type",
        "kind",
        "brand",
        "status",
        "count",
        "at",
        "date",
        "enabled",
        # Spanish: tipo, estado, fecha, verificado, confirmado, marca, cantidad, activo
        "tipo",
        "estado",
        "fecha",
        "verificado",
        "confirmado",
        "marca",
        "cantidad",
        "activo",
    }
)


_METADATA_FIRST = frozenset({"tipo", "estado", "fecha", "marca", "cantidad", "total", "count"})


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
    # English puts the descriptive word last (email_verified); Spanish puts it first
    # (tipo_tarjeta, estado_tarjeta, fecha_curp).
    if len(words) > 1 and (words[-1] in _METADATA_WORDS or words[0] in _METADATA_FIRST):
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


def decided(policy: Policy | None) -> set[str]:
    """Lowercased ``table.column`` entries a policy already hides, masks, classifies or clears."""
    found: set[str] = set()
    if policy is not None:
        for source in (
            policy.hidden_columns,
            policy.masked_columns,
            policy.column_classes or {},
            policy.not_sensitive or {},
        ):
            found |= {entry.lower() for entry in source}
    return found


def proposal(
    schema: Mapping[str, tuple[str, ...]],
    policy: Policy | None = None,
    sample: Mapping[str, tuple[str, int, int]] | None = None,
) -> dict[str, dict[str, Any]]:
    """Which ``column_classes`` to add for the columns whose names point to a class.

    Columns a policy already hides, masks, classifies or cleared with ``not_sensitive`` are
    left out. Names only: it never reads a value, so a column it misses stays unprotected and a
    column it flags may be a false positive. The result is a patch for a person to review.
    """
    skip = decided(policy)
    columns: dict[str, str] = {}
    evidence: dict[str, str] = {}
    for table, names in sorted(schema.items()):
        for name in names:
            entry = f"{table}.{name}"
            if entry.lower() in skip:
                continue
            by_name = class_of_name(name)
            by_value = sample.get(entry) if sample is not None else None
            if by_name is not None and by_value is not None and by_value[0] == by_name:
                columns[entry] = by_name
                evidence[entry] = f"name and values ({by_value[1]} of {by_value[2]} sampled)"
            elif by_name is not None:
                columns[entry] = by_name
                evidence[entry] = (
                    "name only (values did not confirm it)" if sample is not None else "name only"
                )
            elif by_value is not None:
                columns[entry] = by_value[0]
                evidence[entry] = f"values only ({by_value[1]} of {by_value[2]} sampled)"
    used = sorted(set(columns.values()))
    return {
        "data_classes": {name: dict(DEFAULT_CLASSES[name]) for name in used},
        "column_classes": columns,
        "evidence": evidence,
    }


def _key(text: str) -> str:
    import json  # noqa: PLC0415

    return text if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.]*", text) else json.dumps(text)


def to_yaml(patch: Mapping[str, Mapping[str, Any]]) -> str:
    """The proposal as YAML, with no dependency on a YAML library."""
    sampled = any("values" in note for note in patch.get("evidence", {}).values())
    lines = [
        "# Proposed from column names and a bounded sample of values: review before use."
        if sampled
        else "# Proposed from column NAMES only: review before use. Nothing was read from the data."
    ]
    classes = patch["data_classes"]
    if not classes:
        return "\n".join([*lines, "# No column name points to a sensitive class.", ""])
    lines.append("data_classes:")
    for name, spec in classes.items():
        inner = ", ".join(f"{k}: {v}" for k, v in spec.items())
        lines.append(f"  {name}: {{{inner}}}")
    lines.append("column_classes:")
    evidence = patch.get("evidence", {})
    for entry, name in patch["column_classes"].items():
        note = f"  # {evidence[entry]}" if entry in evidence else ""
        lines.append(f"  {_key(entry)}: {name}{note}")
    return "\n".join([*lines, ""])


# --- value validators (used only by `classify --sample`) ------------------------------------

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]{2,}$")
_CURP = re.compile(r"^[A-Z]{4}\d{6}[HM][A-Z]{2}[B-DF-HJ-NP-TV-Z]{3}[A-Z0-9]\d$")
_RFC = re.compile(r"^[A-ZÑ&]{3,4}\d{6}[A-Z0-9]{3}$")
_SSN = re.compile(r"^\d{3}-\d{2}-\d{4}$")


def luhn(text: str) -> bool:
    """The Luhn check of a card number written with digits, spaces or dashes (13 to 19 digits)."""
    digits = re.sub(r"[ -]", "", text)
    if not digits.isdigit() or not 13 <= len(digits) <= 19:
        return False
    total = 0
    for index, char in enumerate(reversed(digits)):
        number = int(char)
        if index % 2 == 1:
            number *= 2
            if number > 9:
                number -= 9
        total += number
    return total % 10 == 0


def clabe(text: str) -> bool:
    """A Mexican CLABE: 18 digits whose last one is the check digit of the first 17."""
    value = text.strip()
    if len(value) != 18 or not value.isdigit():
        return False
    weights = (3, 7, 1)
    total = sum((int(d) * weights[i % 3]) % 10 for i, d in enumerate(value[:17]))
    return (10 - total % 10) % 10 == int(value[17])


def iban(text: str) -> bool:
    """An IBAN: 15 to 34 characters whose mod-97 check passes."""
    value = re.sub(r"\s", "", text).upper()
    if not 15 <= len(value) <= 34 or not value.isalnum() or not value[:2].isalpha():
        return False
    moved = value[4:] + value[:4]
    number = "".join(str(int(c, 36)) for c in moved)
    return int(number) % 97 == 1


def _email(text: str) -> bool:
    return _EMAIL.match(text.strip()) is not None


def _curp(text: str) -> bool:
    return _CURP.match(text.strip().upper()) is not None


def _rfc(text: str) -> bool:
    return _RFC.match(text.strip().upper()) is not None


def _ssn(text: str) -> bool:
    return _SSN.match(text.strip()) is not None


#: Class -> checks, any of which makes a value "look like" the class. No validator for phone
#: numbers or credentials: too ambiguous to tell from other text, so they stay name-only.
VALIDATORS: Mapping[str, tuple[Callable[[str], bool], ...]] = MappingProxyType(
    {
        "email": (_email,),
        "national_id": (_curp, _rfc, _ssn),
        "card_number": (luhn,),
        "bank_account": (clabe, iban),
    }
)
# --- value patterns for literals in a query (``literal_check``) -------------------------------
# Searched inside a literal, not matched against all of it, so ``LIKE '%000-12-3456%'`` is seen.

# Bounded runs (local part 64, domain 255, label 63) keep the search linear on padded input.
_SEARCH_EMAIL = re.compile(r"[^@\s'\"]{1,64}@[^@\s'\"]{1,255}\.[^@\s'\"]{2,63}")
_SEARCH_SSN = re.compile(r"(?<!\d)\d{3}-\d{2}-\d{4}(?!\d)")
_SEARCH_CURP = re.compile(
    r"(?<![A-Za-z0-9])[A-Za-z]{4}\d{6}[HMhm][A-Za-z]{2}[A-Za-z]{3}[A-Za-z0-9]\d(?![A-Za-z0-9])"
)
_SEARCH_CARD = re.compile(r"(?<![\d-])\d(?:[ -]?\d){12,18}(?![\d-])")
# A phone needs a ``+`` prefix or separators; a bare run of digits is too often an ordinary number.
_SEARCH_PHONE = re.compile(
    r"(?<![\w+])(?:\+\d{1,3}[ .-]?(?:\(?\d{2,4}\)?[ .-]?){2,4}\d{2,4}"
    r"|\(\d{3}\)[ .-]?\d{3}[ .-]?\d{4}|\d{3}[ .-]\d{3}[ .-]\d{4})(?![\w-])"
)
# Well-known secret shapes: payment-provider keys, cloud and VCS tokens, chat tokens, JWTs.
_SEARCH_CREDENTIAL = re.compile(
    r"(?<![A-Za-z0-9])(?:(?:sk|pk|rk)_(?:live|test)_[A-Za-z0-9_]{8,}|sk-[A-Za-z0-9_-]{20,}"
    r"|AKIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{30,}|xox[abprs]-[A-Za-z0-9-]{10,}"
    r"|eyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]{10,})"
)
_DIGITS = re.compile(r"\d")

#: Classes ``literal_class`` can recognise in a literal, in the order they are checked.
LITERAL_CLASSES: tuple[str, ...] = (
    "national_id",
    "card_number",
    "email",
    "phone",
    "bank_account",
    "credential",
)


def _phone_digits(text: str) -> bool:
    return 10 <= len(_DIGITS.findall(text)) <= 15


def literal_class(text: str, classes: Collection[str]) -> str | None:
    """The first of ``classes`` that ``text`` (a string or number literal) contains, else None.

    Looks for the value patterns of the class (a dashed SSN or a CURP for ``national_id``; 13 to
    19 digits passing Luhn for ``card_number``; an address for ``email``; a ``+`` or separated
    number for ``phone``; a CLABE or IBAN for ``bank_account``; a known key or token shape
    for ``credential``). Only the class name is
    returned, never the text.
    """
    for name in LITERAL_CLASSES:
        if name not in classes:
            continue
        if name == "national_id" and (_SEARCH_SSN.search(text) or _SEARCH_CURP.search(text)):
            return name
        if name == "card_number" and any(luhn(m.group()) for m in _SEARCH_CARD.finditer(text)):
            return name
        if name == "email" and _SEARCH_EMAIL.search(text):
            return name
        if name == "phone" and any(_phone_digits(m.group()) for m in _SEARCH_PHONE.finditer(text)):
            return name
        if name == "credential" and _SEARCH_CREDENTIAL.search(text):
            return name
        if name == "bank_account":
            digits = re.sub(r"[ -]", "", text)
            if clabe(digits) or (iban(text) and not text.strip().isdigit()):
                return name
    return None


MIN_SAMPLED = 3  # fewer non-empty values than this say nothing
MATCH_SHARE = 0.8  # share of the sampled values that must pass a class's check


def class_of_values(values: Sequence[str]) -> tuple[str, int, int] | None:
    """The class most of ``values`` look like, with how many matched and how many were checked.

    ``None`` when there are too few values or no class reaches ``MATCH_SHARE``. The values
    are never returned or kept.
    """
    checked = [v for v in values if v and v.strip()]
    if len(checked) < MIN_SAMPLED:
        return None
    best: tuple[str, int] | None = None
    for name, checks in VALIDATORS.items():
        hits = sum(1 for v in checked if any(check(v) for check in checks))
        if hits / len(checked) >= MATCH_SHARE and (best is None or hits > best[1]):
            best = (name, hits)
    return None if best is None else (best[0], best[1], len(checked))


# --- bounded, read-only sampling (``classify --sample N``) ------------------------------------

MAX_SAMPLE = 1000  # most values read per column, whatever the caller asks for
MAX_COLUMNS = 500  # most columns sampled in one run


def sample_values(
    url: str,
    schema: Mapping[str, tuple[str, ...]],
    skip: Collection[str],
    size: int,
) -> dict[str, tuple[str, int, int]]:
    """Look at up to ``size`` values of each column not in ``skip`` and say which look sensitive.

    Returns ``{"table.column": (class, matched, checked)}``. Each column costs one
    ``SELECT ... WHERE col IS NOT NULL LIMIT size`` in a read-only transaction that is rolled
    back; PostgreSQL and MySQL also get a statement timeout. Values stay in memory for the check
    and are dropped: nothing returned or printed contains one. A column that can't be read is
    skipped (the error is never shown: it can carry the URL).
    """
    from sqlalchemy import column, create_engine, select, table, text  # noqa: PLC0415
    from sqlalchemy.types import String  # noqa: PLC0415

    limit = max(1, min(size, MAX_SAMPLE))
    found: dict[str, tuple[str, int, int]] = {}
    engine = create_engine(url)
    try:
        sampled = 0
        for qualified, names in sorted(schema.items()):
            schema_name, _, bare = qualified.rpartition(".")
            for name in names:
                entry = f"{qualified}.{name}"
                if entry.lower() in {s.lower() for s in skip} or sampled >= MAX_COLUMNS:
                    continue
                sampled += 1
                source = table(bare or qualified, column(name), schema=schema_name or None)
                query = (
                    select(column(name).cast(String))
                    .select_from(source)
                    .where(column(name).is_not(None))
                    .limit(limit)
                )
                try:
                    with engine.connect() as conn:
                        _read_only(conn, text)
                        values = [str(row[0]) for row in conn.execute(query)]
                        conn.rollback()
                except Exception:  # unreadable or incompatible column: skip, show nothing
                    continue
                verdict = class_of_values(values)
                if verdict is not None:
                    found[entry] = verdict
    finally:
        engine.dispose()
    return found


def _read_only(conn: Any, text: Any) -> None:
    """Make the open transaction read-only and bounded in time, as far as the backend allows."""
    name = conn.dialect.name
    if name == "postgresql":
        conn.execute(text("SET TRANSACTION READ ONLY"))
        conn.execute(text("SET LOCAL statement_timeout = 5000"))
    elif name in ("mysql", "mariadb"):
        conn.execute(text("SET TRANSACTION READ ONLY"))
        if getattr(conn.dialect, "is_mariadb", False):
            conn.execute(text("SET SESSION max_statement_time = 5"))
        else:
            conn.execute(text("SET SESSION max_execution_time = 5000"))
    elif name == "sqlite":
        conn.execute(text("PRAGMA query_only = ON"))
