"""Rule 7: row filters injected as derived tables, with context values bound as literals."""

from __future__ import annotations

import datetime
import math
import re
from collections.abc import Mapping
from dataclasses import replace
from decimal import Decimal
from typing import Any, cast

import sqlglot
from sqlglot import exp
from sqlglot.dialects.dialect import Dialect
from sqlglot.errors import SqlglotError

from sqlguardllm._compiled import Compiled, RowFilter
from sqlguardllm._names import TableName, find, matches, table_name
from sqlguardllm.messages import violation
from sqlguardllm.result import PolicyError, Violation, ViolationCode
from sqlguardllm.rules.sources import PhysicalRef
from sqlguardllm.rules.statement import WRITE_NODES

_PLACEHOLDER = re.compile(r"\{([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\}")
_SCALARS = (bool, int, float, Decimal, str, datetime.date, datetime.datetime)
_MISSING = object()


def compile_filter(table: TableName, template: str, dialect_name: str) -> RowFilter:
    """Parse a filter template once, replacing each placeholder with a sentinel column."""
    placeholders: dict[str, str] = {}

    def to_sentinel(match: re.Match[str]) -> str:
        sentinel = f"__sqlguard_ph_{len(placeholders)}__"
        placeholders[sentinel] = match.group(1)
        return sentinel

    text = _PLACEHOLDER.sub(to_sentinel, template)
    try:
        condition = cast(exp.Expression, sqlglot.condition(text, dialect=dialect_name))
    except SqlglotError as exc:
        raise PolicyError(f"row filter for {table} is not valid SQL: {template!r}") from exc
    for query in condition.find_all(exp.Query):
        if _parent_link(cast(exp.Expression, query)) is None:
            raise PolicyError(
                f"row filter for {table} can't contain subqueries, except "
                f"'column IN (SELECT key FROM parent_table)': {template!r}"
            )
    if condition.find(*WRITE_NODES):
        raise PolicyError(f"row filter for {table} can't contain statements: {template!r}")

    for sentinel, path in placeholders.items():
        columns = [c for c in condition.find_all(exp.Column) if c.name == sentinel]
        identifiers = [i for i in condition.find_all(exp.Identifier) if i.name == sentinel]
        if not columns or any(c.table for c in columns) or len(identifiers) != len(columns):
            raise PolicyError(
                f"placeholder {{{path}}} in the row filter for {table} must be used as a value, "
                "not inside quotes, as a name or as a function"
            )
    return RowFilter(table=table, template=template, condition=condition, placeholders=placeholders)


def _parent_link(query: exp.Expression) -> tuple[exp.Select, exp.Table] | None:
    """The parts of ``column IN (SELECT key FROM parent_table)``, the only subquery accepted."""
    select = query.unnest() if isinstance(query, exp.Subquery) else query
    if not isinstance(select, exp.Select) or len(select.expressions) != 1:
        return None
    if {key for key, value in select.args.items() if value} - {"kind", "expressions", "from_"}:
        return None
    wrapper = select.parent
    test = wrapper.parent if isinstance(wrapper, exp.Subquery) else None
    source = select.args.get("from_")
    table = source.this if isinstance(source, exp.From) else None
    key = select.expressions[0]
    if (
        not isinstance(test, exp.In)
        or test.args.get("query") is not wrapper
        or not isinstance(test.this, exp.Column)
        or not isinstance(key, exp.Column)
        or isinstance(key.this, exp.Star)
        or key.table
        or test.find_ancestor(exp.Not) is not None
        or not isinstance(table, exp.Table)
        or not isinstance(table.this, exp.Identifier)
        or {name for name, value in table.args.items() if value} - {"this", "db", "catalog"}
    ):
        return None
    return select, table


def _inside_query(node: exp.Expression) -> bool:
    return node.find_ancestor(exp.Select) is not None


def link_parents(
    filters: Mapping[TableName, RowFilter], dialect: Dialect, default_schema: str | None
) -> dict[TableName, RowFilter]:
    """Put the filter of each parent table inside ``column IN (SELECT key FROM parent_table)``.

    The lines of an invoice rarely say whose they are: the invoice does. The parent needs a
    filter of its own, which can go through another parent.
    """

    def link(name: TableName, path: tuple[TableName, ...]) -> RowFilter:
        if name in path:
            raise PolicyError(f"the row filters of {name} and {path[-1]} read each other")
        own = filters[name]
        condition = own.condition.copy()
        placeholders = dict(own.placeholders)
        parents: set[TableName] = set()
        for select in list(condition.find_all(exp.Select)):
            table = select.args["from_"].this
            wanted = table_name(table, dialect)
            entry = find(filters.keys(), wanted, default_schema)
            if entry is None:
                raise PolicyError(
                    f"row filter for {name} reads {wanted}, which has no row filter of its own"
                )
            parent = link(entry, (*path, name))
            parents |= {wanted, *parent.parents}
            alias = f"sqlguard_parent_{len(path) + 1}"
            inner = parent.condition.copy()
            for column in list(inner.find_all(exp.Column)):
                if column.name in parent.placeholders:
                    sentinel = f"__sqlguard_ph_{len(placeholders)}__"
                    placeholders[sentinel] = parent.placeholders[column.name]
                    column.set("this", exp.to_identifier(sentinel))
                elif not _inside_query(column):
                    for part in ("db", "catalog"):
                        column.set(part, None)
                    column.set("table", exp.to_identifier(alias))
            table.set("alias", exp.TableAlias(this=exp.to_identifier(alias)))
            select.expressions[0].set("table", exp.to_identifier(alias))
            select.set("where", exp.Where(this=inner))
        return replace(
            own, condition=condition, placeholders=placeholders, parents=frozenset(parents)
        )

    return {name: link(name, ()) for name in filters}


class _ContextError(Exception):
    def __init__(self, code: ViolationCode, detail: str) -> None:
        self.code = code
        self.detail = detail
        super().__init__(detail)


ContextError = _ContextError  # public name for the write rules


def _resolve(context: Any, path: str) -> Any:
    current = context
    for part in path.split("."):
        if isinstance(current, Mapping):
            current = current.get(part, _MISSING)
        else:
            current = getattr(current, part, _MISSING)
        if current is _MISSING:
            return _MISSING
    return current


def _literal(value: Any, path: str) -> exp.Expression:
    if value is None:
        return exp.null()
    if not isinstance(value, _SCALARS):
        raise _ContextError(ViolationCode.INVALID_CONTEXT, f"{{{path}}} ({type(value).__name__})")
    if isinstance(value, float) and not math.isfinite(value):
        raise _ContextError(ViolationCode.INVALID_CONTEXT, f"{{{path}}} (non-finite number)")
    return cast(exp.Expression, exp.convert(value))


def bind(row_filter: RowFilter, context: Any) -> exp.Expression:
    """The filter condition with every placeholder replaced by safe literals."""
    condition = row_filter.condition.copy()
    for column in list(condition.find_all(exp.Column)):
        path = row_filter.placeholders.get(column.name)
        if path is None:
            continue
        value = _resolve(context, path)
        if value is _MISSING:
            raise _ContextError(ViolationCode.MISSING_CONTEXT, f"{{{path}}}")
        if isinstance(value, (list, tuple, set, frozenset)):
            items = sorted(value, key=repr) if isinstance(value, (set, frozenset)) else list(value)
            literals = [_literal(item, path) for item in items] or [exp.null()]
            parent = column.parent
            if not (isinstance(parent, exp.In) and column.arg_key == "expressions"):
                raise _ContextError(
                    ViolationCode.INVALID_CONTEXT,
                    f"{{{path}}} (a list can only be used inside IN (...))",
                )
            current = list(parent.expressions)
            index = next(i for i, node in enumerate(current) if node is column)
            parent.set("expressions", [*current[:index], *literals, *current[index + 1 :]])
        else:
            column.replace(_literal(value, path))
    return condition


def _hidden_parents(targets: list[tuple[PhysicalRef, TableName]], compiled: Compiled) -> str:
    """The parent table whose name a ``WITH`` of the query takes, if any.

    The filter would then read the rows that the query made up, and not the table.
    """
    parents = {
        parent.name.casefold()
        for _, entry in targets
        for parent in compiled.filters[entry].parents
        if parent.db is None
    }
    if not parents:
        return ""
    for cte in targets[0][0].table.root().find_all(exp.CTE):
        if cte.alias.casefold() in parents:
            return cte.alias
    return ""


def _drop_schema(table: exp.Table, name: TableName, compiled: Compiled) -> None:
    """``sales.invoices.total`` becomes ``invoices.total``: the filtered table has no schema."""
    select = table.find_ancestor(exp.Select)
    if select is None:
        return
    for column in select.find_all(exp.Column):
        if not column.args.get("db"):
            continue
        parts = {"this": "table", "db": "db", "catalog": "catalog"}
        written = table_name(
            exp.Table(**{key: column.args.get(part) for key, part in parts.items()}),
            compiled.dialect,
        )
        schema = compiled.default_schema
        if matches(written, name, schema) or matches(name, written, schema):
            column.set("db", None)
            column.set("catalog", None)


def apply_filters(
    refs: list[PhysicalRef], compiled: Compiled, context: Any
) -> tuple[list[tuple[str, str]], list[Violation]]:
    """Replace each filtered table occurrence with a filtered derived table.

    Returns one ``(table, bound condition)`` pair per filtered occurrence, or the violations.
    """
    if not compiled.filters:
        return [], []
    lang = compiled.language
    bound: dict[TableName, exp.Expression] = {}
    problems: list[Violation] = []
    targets: list[tuple[PhysicalRef, TableName]] = []

    for ref in refs:
        entry = find(compiled.filters.keys(), ref.name, compiled.default_schema)
        if entry is None:
            continue
        if entry not in bound:
            try:
                bound[entry] = bind(compiled.filters[entry], context)
            except _ContextError as problem:
                problems.append(violation(problem.code, problem.detail, lang))
                continue
        if ref.table.args.get("laterals") or ref.table.args.get("joins"):
            problems.append(
                violation(ViolationCode.TABLE_NOT_ALLOWED, f"{ref.name} (unsupported syntax)", lang)
            )
            continue
        targets.append((ref, entry))

    hiding = _hidden_parents(targets, compiled)
    if hiding:
        detail = f"{hiding} (a WITH query can't take the name of a table that filters another)"
        problems.append(violation(ViolationCode.TABLE_NOT_ALLOWED, detail, lang))

    if problems:
        return [], list({(v.code, v.detail): v for v in problems}.values())

    applied: list[tuple[str, str]] = []
    for ref, entry in targets:
        table = ref.table
        condition = bound[entry].copy()
        inner = table.copy()
        for key in ("alias", "pivots"):
            inner.set(key, None)
        alias = table.args.get("alias")
        new_alias = alias.copy() if alias is not None else exp.TableAlias(this=table.this.copy())
        derived = exp.Subquery(
            this=exp.select("*").from_(inner).where(condition),
            alias=new_alias,
        )
        if table.args.get("pivots"):
            derived.set("pivots", [p.copy() for p in table.args["pivots"]])
        if alias is None:
            _drop_schema(table, ref.name, compiled)
        table.replace(derived)
        applied.append((str(ref.name), condition.sql(dialect=compiled.dialect_name)))
    return applied, []
