"""Experimental positional result protection for trusted backend integrations."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

import sqlglot
from sqlglot import exp

from sqlguardllm.policy import MASK_STRATEGIES
from sqlguardllm.span_redaction import Detector, redact_spans

_NAME = re.compile(r"[a-z_][a-z0-9_]*\Z")


class DeliveryDenied(ValueError):
    def __init__(self) -> None:
        super().__init__("result delivery denied")


@dataclass(frozen=True)
class Field:
    """Trusted provenance at a result ordinal, including any database-applied mask."""

    label: str
    source: str
    applied_mask: str | None = None


class ResultPolicy:
    """A mapping of source fields to plain, null, redact, redact_spans, partial or hash."""

    def __init__(self, fields: Mapping[str, str], detectors: Sequence[Detector] = ()) -> None:
        if not fields or any(
            len(k.split(".")) != 2
            or not all(_NAME.fullmatch(n) for n in k.split("."))
            or v not in {*MASK_STRATEGIES, "plain"}
            for k, v in fields.items()
        ):
            raise ValueError("expected lowercase table.column keys and known result strategies")
        self.fields = MappingProxyType(dict(fields))
        self.detectors = tuple(detectors)

    def project(self, sql: str, dialect: str, applied: Mapping[str, str]) -> list[Field]:
        """Resolve simple SELECT columns against one unqualified backend-approved relation."""
        stmt = sqlglot.parse_one(sql, read=dialect)
        if not isinstance(stmt, exp.Select) or any(
            k not in {"expressions", "from_", "where", "order", "limit", "offset"} and v
            for k, v in stmt.args.items()
        ):
            raise DeliveryDenied()
        source = stmt.args.get("from_")
        table = source.this if isinstance(source, exp.From) else None
        if (
            not isinstance(table, exp.Table)
            or set(table.args) - {"this"}
            or not isinstance(table.this, exp.Identifier)
            or not _NAME.fullmatch(table.name)
            or table.this.quoted
        ):
            raise DeliveryDenied()
        if len(list(stmt.find_all(exp.Select))) != 1 or len(list(stmt.find_all(exp.Table))) != 1:
            raise DeliveryDenied()
        fields = []
        for projection in stmt.expressions:
            col = projection.this if isinstance(projection, exp.Alias) else projection
            if (
                not isinstance(col, exp.Column)
                or col.is_star
                or len(col.parts) > 2
                or not isinstance(col.this, exp.Identifier)
                or col.this.quoted
                or (col.table and col.table != table.name)
                or not _NAME.fullmatch(col.name)
            ):
                raise DeliveryDenied()
            name = table.name + "." + col.name
            if name not in self.fields:
                raise DeliveryDenied()
            fields.append(Field(projection.alias_or_name, name, applied.get(name)))
        return fields

    def protect(
        self, fields: Sequence[Field], labels: Sequence[str], rows: Iterable[Sequence[Any]]
    ) -> list[list[Any]]:
        """Check positional driver labels and provenance before releasing any row."""
        if not fields or [f.label for f in fields] != list(labels):
            raise DeliveryDenied()
        strategies = []
        for field in fields:
            strategy = self.fields.get(field.source)
            if strategy is None or field.applied_mask not in (None, *MASK_STRATEGIES):
                raise DeliveryDenied()
            if field.applied_mask and strategy not in (
                "plain",
                field.applied_mask,
                "null",
                "redact",
                # whole-value prior masks leave nothing to redact; hash and partial are refused
                *(("redact_spans",) if field.applied_mask in ("null", "redact") else ()),
            ):
                raise DeliveryDenied()
            strategies.append("plain" if strategy == field.applied_mask else strategy)
        output = []
        for row in rows:
            if len(row) != len(fields):
                raise DeliveryDenied()
            output.append(
                [_protect(x, s, self.detectors) for x, s in zip(row, strategies, strict=True)]
            )
        return output


def _protect(value: Any, strategy: str, detectors: Sequence[Detector] = ()) -> Any:
    if strategy == "null":
        return None
    if strategy == "redact":
        return "***"
    if value is None or strategy == "plain":
        return value
    if strategy == "redact_spans":
        if isinstance(value, str):
            try:
                return redact_spans(value, detectors)
            except Exception:  # a faulty detector must never let the raw value through
                raise DeliveryDenied() from None
        if isinstance(value, (int, float)):
            return value
        raise DeliveryDenied()
    if not isinstance(value, (str, int, float)):
        raise DeliveryDenied()
    if strategy == "partial":
        return str(value)[:2] + "***"
    return hashlib.sha256(str(value).encode()).hexdigest()
