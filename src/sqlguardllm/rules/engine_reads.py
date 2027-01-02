"""Reads and calls that one engine writes in its own way, so the general rules don't see them.

- ``MATCH_RECOGNIZE`` and DuckDB's ``PIVOT t`` / ``UNPIVOT t`` read every column of the table they
  wrap, outside the scopes that the column rules go through.
- ClickHouse: ``id IN employees`` reads a table, ``WITH ssn AS x`` names a column, and
  ``c.COLUMNS('ssn')`` picks columns by pattern.
- Oracle calls a function without parentheses, and ``seq.NEXTVAL`` moves a sequence.
"""

from __future__ import annotations

from typing import cast

from sqlglot import exp

from sqlguardllm._compiled import Compiled
from sqlguardllm.data.denied_functions import default_denylist
from sqlguardllm.messages import violation
from sqlguardllm.result import Violation, ViolationCode
from sqlguardllm.rules.functions import is_denied
from sqlguardllm.rules.sources import PhysicalRef, is_cte_name, protected_columns

_WRAPPERS = tuple(
    cls for cls in (getattr(exp, "MatchRecognize", None), exp.Pivot) if isinstance(cls, type)
)
_SEQUENCE_DIALECTS = frozenset({"oracle", "snowflake"})


def _wrapper(table: exp.Table) -> str | None:
    """The construct that reads all of ``table`` before the query does, if there is one."""
    node = table.parent
    while node is not None and not isinstance(node, exp.Query):
        if isinstance(node, _WRAPPERS):
            if isinstance(node, exp.Pivot):
                return "UNPIVOT" if node.args.get("unpivot") else "PIVOT"
            return "MATCH_RECOGNIZE"
        node = node.parent
    # Older sqlglot versions keep it in the query, next to the FROM, instead of around the table.
    return "MATCH_RECOGNIZE" if node is not None and node.args.get("match") else None


def _wrapped_tables(refs: list[PhysicalRef], compiled: Compiled) -> list[str]:
    found = []
    for ref in refs:
        wrapper = _wrapper(ref.table)
        if wrapper is not None and protected_columns(ref.name, compiled):
            found.append(f"{wrapper} over {ref.name}")
    return found


def _patterns(root: exp.Expression, refs: list[PhysicalRef], compiled: Compiled) -> list[str]:
    """``c.COLUMNS('regex')``, which sqlglot reads as a call to a function of that name."""
    if not any(protected_columns(ref.name, compiled) for ref in refs):
        return []
    return [
        call.sql(dialect=compiled.dialect_name)[:80]
        for call in root.find_all(exp.Anonymous)
        if call.name.lower() == "columns"
    ]


def _named_expressions(
    root: exp.Expression, refs: list[PhysicalRef], compiled: Compiled
) -> list[str]:
    """Protected columns inside ``WITH <expression> AS name``, which has no scope of its own."""
    protected = {
        column: ref.name for ref in refs for column in protected_columns(ref.name, compiled)
    }
    if not protected:
        return []
    found = []
    for cte in root.find_all(exp.CTE):
        body = cte.this
        if not isinstance(body, exp.Expression) or isinstance(body.unnest(), exp.Query):
            continue
        for node in body.find_all(exp.Column, exp.Star, exp.Columns):
            if isinstance(node, exp.Column) and not isinstance(node.this, exp.Star):
                found += [
                    f"{protected[part.name.casefold()]}.{part.name}"
                    for part in node.parts
                    if part.name.casefold() in protected
                ]
            else:
                found.append(f"* in WITH {cte.alias}")
        for part in body.find_all(exp.Identifier):
            if part.name.casefold() in protected:
                found.append(f"{protected[part.name.casefold()]}.{part.name}")
    return found


def _tables_after_in(root: exp.Expression, compiled: Compiled) -> list[str]:
    """``id IN employees`` and ``id IN (employees)``: ClickHouse looks for a table first."""
    found = []
    for node in root.find_all(exp.In):
        names = [node.args.get("field"), *node.expressions[:1]]
        if len(node.expressions) > 1:
            names = []
        for name in names:
            inner = name.unnest() if isinstance(name, exp.Expression) else None
            if not isinstance(inner, exp.Column | exp.Identifier | exp.Dot):
                continue
            identifier = inner.this if isinstance(inner, exp.Column) else inner
            qualified = isinstance(inner, exp.Dot) or bool(inner.args.get("table"))
            if (
                not qualified
                and isinstance(identifier, exp.Identifier)
                and is_cte_name(identifier, inner, compiled.dialect_name)
            ):
                continue
            found.append(inner.sql(dialect=compiled.dialect_name)[:80])
    return found


def _calls_without_parentheses(root: exp.Expression, compiled: Compiled) -> list[str]:
    """Oracle: ``SELECT staff_report FROM dual`` and ``pkg.fn``, which look like columns."""
    own = compiled.denied - default_denylist(compiled.dialect_name)
    found = []
    for column in root.find_all(exp.Column):
        parts = [part.name.lower() for part in column.parts]
        names = [".".join(parts[i:]) for i in range(len(parts))]
        # A bare name is far more often a column: only the policy's own entries count there.
        if any(is_denied(name, compiled.denied) for name in names[:-1]) or parts[-1] in own:
            found.append(names[0])
    return found


def _next_values(root: exp.Expression) -> list[str]:
    return [
        ".".join(part.name for part in column.parts).lower()
        for column in root.find_all(exp.Column)
        if column.name.lower() == "nextval" and column.args.get("table")
    ]


def check_engine_reads(
    root: exp.Expression, refs: list[PhysicalRef], compiled: Compiled
) -> list[Violation]:
    """Reject the reads and calls listed at the top of this module."""
    dialect = compiled.dialect_name
    hidden = _wrapped_tables(refs, compiled) + _patterns(root, refs, compiled)
    tables: list[str] = []
    functions: list[str] = []
    writes: list[str] = []
    if dialect == "clickhouse":
        hidden += _named_expressions(root, refs, compiled)
        tables = _tables_after_in(root, compiled)
        # As `SET` would: a query does not change the limits or the logging of its session.
        if any(select.args.get("settings") for select in root.find_all(exp.Query)):
            writes = ["SETTINGS"]
    if dialect == "oracle":
        functions = _calls_without_parentheses(root, compiled)
    if dialect in _SEQUENCE_DIALECTS and "nextval" in compiled.denied:
        functions += _next_values(root)
    return [
        violation(code, detail, compiled.language)
        for code, details in (
            (ViolationCode.HIDDEN_COLUMN, hidden),
            (ViolationCode.TABLE_NOT_ALLOWED, tables),
            (ViolationCode.DENIED_FUNCTION, functions),
            (ViolationCode.WRITE_OPERATION, writes),
        )
        for detail in cast(list[str], list(dict.fromkeys(details)))
    ]
