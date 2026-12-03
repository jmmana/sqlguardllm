"""Verified queries: approved, read-only business queries that an MCP agent can run by name.

Experimental: not covered by the 1.x stability guarantee (see docs/STABILITY.md); it may
change in a minor release.

A generated query can pass every policy check and still calculate the wrong metric: gross
sales where the business means net sales. A catalog lets a data team publish the reviewed
definition once. The agent asks for ``net_sales_by_month`` with typed values; the server owns the
SQL. Approval grants **no** extra privileges: a catalog query still goes through the policy (tables,
columns, masks, row filters, the row limit), the read-only transaction and the timeout.

The file (YAML or JSON), kept in git next to the policy::

    version: "2026-12-01"
    dialect: postgres
    queries:
      - id: net_sales_by_month
        description: Net sales (total minus discount) per month.
        roles: [analyst, manager]          # optional: every role when omitted
        sql: >
          SELECT date_trunc('month', issued_at) AS month, SUM(total - discount) AS net_sales
          FROM invoices WHERE issued_at >= :from_date AND issued_at < :to_date GROUP BY 1
        params:
          from_date: {type: date, required: true}
          to_date: {type: date, required: true}

Values are only ever *bound* to the ``:name`` placeholders, never written into the SQL.
"""

from __future__ import annotations

import datetime
import math
import re
import secrets
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from sqlguardllm.guard import Guard
from sqlguardllm.policy import read_mapping
from sqlguardllm.result import PolicyError

__all__ = ["Catalog", "CatalogError", "Param", "VerifiedQuery", "check_against_policy"]

TYPES = ("string", "integer", "number", "boolean", "date")
MAX_STRING = 200  # longest string value, unless the parameter says less
_ID = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_NAME = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_KEYS = {"id", "description", "sql", "params", "roles"}
_PARAM_KEYS = {
    "type",
    "description",
    "required",
    "default",
    "enum",
    "minimum",
    "maximum",
    "max_length",
}
_INT64 = 2**63


class CatalogError(PolicyError):
    """The catalog is invalid, or a call does not fit it. The message never holds a value."""


@dataclass(frozen=True)
class Param:
    """One typed parameter of a verified query."""

    name: str
    type: str
    description: str = ""
    required: bool = True
    default: Any = None
    enum: tuple[Any, ...] = ()
    minimum: float | None = None
    maximum: float | None = None
    max_length: int = MAX_STRING

    def schema(self) -> dict[str, Any]:
        """The parameter as JSON Schema, for the discovery tool."""
        kind = {"date": "string", "number": "number"}.get(self.type, self.type)
        data: dict[str, Any] = {"type": kind}
        if self.type == "date":
            data["format"] = "date"
        if self.description:
            data["description"] = self.description
        if self.enum:
            data["enum"] = list(self.enum)
        if self.minimum is not None:
            data["minimum"] = self.minimum
        if self.maximum is not None:
            data["maximum"] = self.maximum
        if self.type == "string":
            data["maxLength"] = self.max_length
        if self.default is not None:
            data["default"] = self.default
        return data

    def convert(self, value: Any) -> Any:
        """The value as the Python type that gets bound, or ``CatalogError`` (no value shown)."""
        label = f"parameter {self.name}"
        if self.type == "boolean":
            if not isinstance(value, bool):
                raise CatalogError(f"{label} must be true or false")
            return value
        if self.type == "integer":
            if isinstance(value, bool) or not isinstance(value, int) or abs(value) >= _INT64:
                raise CatalogError(f"{label} must be an integer")
            return self._range(value, label)
        if self.type == "number":
            if isinstance(value, bool) or not isinstance(value, int | float):
                raise CatalogError(f"{label} must be a number")
            if not math.isfinite(value):
                raise CatalogError(f"{label} must be a finite number")
            return self._range(value, label)
        if not isinstance(value, str):
            raise CatalogError(f"{label} must be a string")
        if self.type == "date":
            try:
                if len(value) != 10:
                    raise ValueError
                converted: Any = datetime.date.fromisoformat(value)
            except ValueError:
                raise CatalogError(f"{label} must be a date written YYYY-MM-DD") from None
            return self._enum(converted, value, label)
        if len(value) > self.max_length:
            raise CatalogError(f"{label} is longer than {self.max_length} characters")
        if "\x00" in value:
            raise CatalogError(f"{label} must not contain NUL characters")
        return self._enum(value, value, label)

    def _range(self, value: Any, label: str) -> Any:
        if self.minimum is not None and value < self.minimum:
            raise CatalogError(f"{label} must be at least {self.minimum:g}")
        if self.maximum is not None and value > self.maximum:
            raise CatalogError(f"{label} must be at most {self.maximum:g}")
        return self._enum(value, value, label)

    def _enum(self, converted: Any, original: Any, label: str) -> Any:
        if self.enum and original not in self.enum:
            raise CatalogError(f"{label} must be one of the values the catalog lists")
        return converted


@dataclass(frozen=True)
class VerifiedQuery:
    """One reviewed query: a stable id, its SQL template and its typed parameters."""

    id: str
    description: str
    sql: str
    params: tuple[Param, ...] = ()
    roles: tuple[str, ...] = ()
    placeholders: frozenset[str] = field(default_factory=frozenset)
    counts: Mapping[str, int] = field(default_factory=dict)

    def allows(self, role: str | None) -> bool:
        """Whether ``role`` may see and run it (every role when the query lists none)."""
        return not self.roles or (role is not None and role in self.roles)

    def describe(self) -> dict[str, Any]:
        """What discovery tells an agent: the id, the description and the parameters."""
        required = [p.name for p in self.params if p.required and p.default is None]
        return {
            "id": self.id,
            "description": self.description,
            "parameters": {
                "type": "object",
                "properties": {p.name: p.schema() for p in self.params},
                "required": required,
                "additionalProperties": False,
            },
        }

    def bind(self, given: Mapping[str, Any] | None) -> dict[str, Any]:
        """Check ``given`` against the declared parameters and return the values to bind.

        Raises ``CatalogError`` for an unknown, missing or invalid parameter. The message names
        parameters, never their values.
        """
        values = dict(given or {})
        known = {p.name for p in self.params}
        unknown = sorted(str(k) for k in values if k not in known)
        if unknown:
            raise CatalogError(f"unknown parameter(s): {', '.join(unknown)}")
        bound: dict[str, Any] = {}
        missing: list[str] = []
        for param in self.params:
            if param.name in values:
                bound[param.name] = param.convert(values[param.name])
            elif param.default is not None:
                bound[param.name] = param.convert(param.default)
            elif param.required:
                missing.append(param.name)
            else:
                bound[param.name] = None
        if missing:
            raise CatalogError(f"missing parameter(s): {', '.join(missing)}")
        return bound


def placeholder_counts(sql: str, dialect: str) -> dict[str, int]:
    """How many times each ``:name`` placeholder of ``sql`` is used. Anything else that binds is
    refused."""
    try:
        statements = [s for s in sqlglot.parse(sql, read=dialect) if s is not None]
    except SqlglotError:
        raise CatalogError("the SQL could not be parsed") from None
    if len(statements) != 1:
        raise CatalogError("a verified query is exactly one statement")
    counts: dict[str, int] = {}
    for node in statements[0].find_all(exp.Placeholder, exp.Parameter):
        name = _placeholder_name(node) if isinstance(node, exp.Placeholder) else None
        if name is None:
            raise CatalogError("write parameters as :name (lowercase letters, digits, _)")
        counts[name] = counts.get(name, 0) + 1
    return counts


def placeholders_of(sql: str, dialect: str) -> frozenset[str]:
    """The names of the ``:name`` placeholders of ``sql``."""
    return frozenset(placeholder_counts(sql, dialect))


def _placeholder_name(node: exp.Expr) -> str | None:
    """The name of a named placeholder, in any dialect's spelling (PostgreSQL's ``%(name)s``
    carries it in an identifier), or ``None`` for ``?``, ``$1`` and the like."""
    name = node.this
    if isinstance(name, exp.Identifier):
        name = name.name
    return name if isinstance(name, str) and _NAME.match(name) else None


def to_bound(sql: str, dialect: str) -> tuple[str, dict[str, int]]:
    """``sql`` ready for SQLAlchemy's ``text()``, and how many times each placeholder is used.

    The SQL is read back after the guard rewrote it, where each dialect spells a placeholder its
    own way (``%(n)s``, ``@n``, ``$n``). Every placeholder is replaced on the tree by a unique
    marker, the SQL is written again, **every remaining colon is escaped** (``::`` casts,
    ``'12:30'``, a tenant value such as ``'a:b'`` that a row filter wrote in) and only then are
    the markers turned into ``:name``. Nothing but a real placeholder can bind a value.
    """
    try:
        tree = sqlglot.parse_one(sql, read=dialect)
    except SqlglotError:
        raise CatalogError("the SQL could not be read back") from None
    token = secrets.token_hex(8)
    names: dict[str, int] = {}
    count = 0
    for node in list(tree.find_all(exp.Placeholder, exp.Parameter)):
        name = _placeholder_name(node) if isinstance(node, exp.Placeholder) else None
        if name is None:
            raise CatalogError("only :name parameters can be bound")
        names[name] = names.get(name, 0) + 1
        count += 1
        node.replace(exp.Var(this=f"__sgbind{token}_{name}__"))
    text = tree.sql(dialect=dialect).replace(":", "\\:")
    text, replaced = re.subn(rf"__sgbind{token}_([a-z][a-z0-9_]*)__", r":\1", text)
    if replaced != count:
        raise CatalogError("a parameter did not survive the rewrite")
    return text, names


def _param(name: str, raw: Any) -> Param:
    if not _NAME.match(name):
        raise CatalogError(f"invalid parameter name: {name!r}")
    if not isinstance(raw, Mapping) or set(raw) - _PARAM_KEYS:
        raise CatalogError(f"parameter {name} takes only: {', '.join(sorted(_PARAM_KEYS))}")
    kind = raw.get("type")
    if kind not in TYPES:
        raise CatalogError(f"parameter {name}: type must be one of {', '.join(TYPES)}")
    required = raw.get("required", True)
    if not isinstance(required, bool):
        raise CatalogError(f"parameter {name}: required must be true or false")
    description = raw.get("description", "")
    if not isinstance(description, str):
        raise CatalogError(f"parameter {name}: description must be a string")
    limits: dict[str, float | None] = {}
    for key in ("minimum", "maximum"):
        value = raw.get(key)
        if value is not None and (
            isinstance(value, bool)
            or not isinstance(value, int | float)
            or kind not in ("integer", "number")
        ):
            raise CatalogError(f"parameter {name}: {key} needs a number on an integer or number")
        limits[key] = value
    if (
        limits["minimum"] is not None
        and limits["maximum"] is not None
        and limits["minimum"] > limits["maximum"]
    ):
        raise CatalogError(f"parameter {name}: minimum is above maximum")
    max_length = raw.get("max_length", MAX_STRING)
    if isinstance(max_length, bool) or not isinstance(max_length, int) or not max_length >= 1:
        raise CatalogError(f"parameter {name}: max_length must be a positive integer")
    enum = raw.get("enum", ())
    if not isinstance(enum, Sequence) or isinstance(enum, str):
        raise CatalogError(f"parameter {name}: enum must be a list")
    param = Param(
        name=name,
        type=kind,
        description=description,
        required=required,
        default=raw.get("default"),
        enum=tuple(enum),
        minimum=limits["minimum"],
        maximum=limits["maximum"],
        max_length=min(max_length, MAX_STRING),
    )
    for sample in (*param.enum, *([param.default] if param.default is not None else [])):
        param.convert(sample)  # a default or enum value that its own type refuses is a mistake
    return param


def _query(raw: Any, index: int, dialect: str) -> VerifiedQuery:
    where = f"query {index}"
    if not isinstance(raw, Mapping) or set(raw) - _KEYS:
        raise CatalogError(f"{where}: takes only {', '.join(sorted(_KEYS))}")
    query_id = raw.get("id")
    if not isinstance(query_id, str) or not _ID.match(query_id):
        raise CatalogError(f"{where}: id must be lowercase letters, digits and _, from a letter")
    where = f"query {query_id}"
    sql, description = raw.get("sql"), raw.get("description")
    if not isinstance(sql, str) or not sql.strip():
        raise CatalogError(f"{where}: sql must be a non-empty string")
    if not isinstance(description, str) or not description.strip():
        raise CatalogError(f"{where}: description must be a non-empty string")
    roles = raw.get("roles", ())
    if (
        isinstance(roles, str)
        or not isinstance(roles, Sequence)
        or not all(isinstance(r, str) and r for r in roles)
    ):
        raise CatalogError(f"{where}: roles must be a list of role names")
    declared = raw.get("params", {})
    if not isinstance(declared, Mapping):
        raise CatalogError(f"{where}: params must map names to definitions")
    try:
        params = tuple(_param(str(name), spec) for name, spec in declared.items())
        counts = placeholder_counts(sql, dialect)
        found = frozenset(counts)
    except CatalogError as exc:
        raise CatalogError(f"{where}: {exc}") from None
    names = {p.name for p in params}
    if found - names:
        raise CatalogError(f"{where}: undeclared parameter(s): {', '.join(sorted(found - names))}")
    if names - found:
        raise CatalogError(f"{where}: unused parameter(s): {', '.join(sorted(names - found))}")
    return VerifiedQuery(
        query_id, description.strip(), sql.strip(), params, tuple(roles), found, counts
    )


def check_against_policy(
    catalog: Catalog,
    guard: Guard,
    context: Mapping[str, Any] | None = None,
    role: str | None = None,
) -> tuple[VerifiedQuery, ...]:
    """Check that every query ``role`` can see passes ``guard`` and keeps all its placeholders.

    Returns those queries. Raises ``CatalogError`` for the first one the policy refuses, or whose
    rewrite (row filters, masks, the limit) would lose a parameter.
    """
    policy = guard.policy
    target = (policy.output_dialect or policy.dialect).lower()
    if catalog.dialect.lower() not in (policy.dialect.lower(), target):
        raise CatalogError(
            f"the catalog is written for {catalog.dialect} but the policy uses {policy.dialect}"
        )
    visible = catalog.visible_to(role)
    for entry in visible:
        result = guard.explain(entry.sql, context)  # not check(): a startup check is no decision
        if not result.ok or result.sql is None:
            codes = ", ".join(sorted(c.value for c in result.codes))
            raise CatalogError(f"query {entry.id} is refused by the policy ({codes})")
        if to_bound(result.sql, target)[1] != entry.counts:
            raise CatalogError(
                f"query {entry.id}: the policy rewrite loses a parameter (a LIMIT given as a "
                "parameter is replaced by the policy's row limit: write a number instead)"
            )
    return visible


@dataclass(frozen=True)
class Catalog:
    """A versioned set of verified queries."""

    version: str
    dialect: str
    queries: tuple[VerifiedQuery, ...]

    def get(self, query_id: str) -> VerifiedQuery | None:
        return next((q for q in self.queries if q.id == query_id), None)

    def visible_to(self, role: str | None) -> tuple[VerifiedQuery, ...]:
        """The queries ``role`` may see, in file order."""
        return tuple(q for q in self.queries if q.allows(role))

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Catalog:
        if set(data) - {"version", "dialect", "queries"}:
            raise CatalogError("a catalog has only version, dialect and queries")
        version = data.get("version")
        if isinstance(version, bool) or not isinstance(version, str | int) or version == "":
            raise CatalogError("version must be a non-empty string or an integer")
        dialect = data.get("dialect", "postgres")
        if not isinstance(dialect, str):
            raise CatalogError("dialect must be a string")
        raw = data.get("queries")
        if not isinstance(raw, Sequence) or isinstance(raw, str) or not raw:
            raise CatalogError("queries must be a non-empty list")
        queries = tuple(_query(item, i, dialect) for i, item in enumerate(raw, 1))
        ids = [q.id for q in queries]
        duplicated = sorted({i for i in ids if ids.count(i) > 1})
        if duplicated:
            raise CatalogError(f"duplicate query id(s): {', '.join(duplicated)}")
        return cls(str(version), dialect, queries)

    @classmethod
    def from_file(cls, path: str | Path) -> Catalog:
        """Load a ``.json``, ``.yaml`` or ``.yml`` catalog."""
        try:
            return cls.from_dict(read_mapping(path))
        except OSError as exc:
            raise CatalogError(f"cannot read the catalog: {type(exc).__name__}") from None
