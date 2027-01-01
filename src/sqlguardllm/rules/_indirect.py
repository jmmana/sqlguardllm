"""Reads that reach a column without naming it the usual way, shared by every column rule.

A rule that only looks at ``table.column`` misses four other ways to read a column:

- a star inside an expression: ``to_jsonb(o.*)``, ``(o.*)::text``, ``OBJECT_CONSTRUCT(*)``;
- a path or a method through the column: ``o.address.city``, ``o.doc.value('(/a)[1]', 'int')``;
- a position or an engine alias: ``$2`` (Snowflake), ``#2`` (DuckDB), ``$IDENTITY`` (SQL Server);
- a table alias that renames the columns: ``users AS u(a, b, c)``, where ``c`` may be any of them.

``indirect_reads`` lists them for one scope. Each rule decides what to do with them.
"""

from __future__ import annotations

from collections.abc import Container, Iterator, Mapping
from dataclasses import dataclass
from typing import Any

from sqlglot import exp
from sqlglot.optimizer.scope import Scope

from sqlguardllm._compiled import Compiled
from sqlguardllm._names import TableName, norm, table_name
from sqlguardllm.rules._whole_row import schema_columns

# A dotted name is never a path into a column here: PostgreSQL needs parentheses (`(col).field`),
# SQL Server only has method calls, MySQL, MariaDB and SQLite have no such types.
_NO_PATH_DIALECTS = frozenset({"postgres", "mysql", "mariadb", "sqlite", "tsql"})
# `a.b` falls back to field `b` of column `a` when table `a` has no column `b`.
_FALLBACK_DIALECTS = frozenset({"duckdb", "spark", "spark2", "databricks", "hive"})
# The only nodes that can hold an indirect read. Most nodes are none of these.
_CANDIDATES = (exp.Column, exp.Table, exp.Star, exp.Dot, exp.PositionalColumn, exp.Parameter)


@dataclass(frozen=True)
class IndirectRead:
    """One indirect read, tied to a source (``qualifier``) or to any source in reach (``None``)."""

    label: str
    qualifier: str | None
    names: frozenset[str] | None  # case-folded columns it may read; None: the whole row
    is_guess: bool = False  # the names may be a schema, a package or an alias, not a column

    def reached(
        self,
        visible: Mapping[str, tuple[TableName, Container[str]]],
        local: Mapping[str, tuple[TableName, Container[str]]],
    ) -> list[str]:
        """What this read reaches among protected columns, described for the violation."""
        if self.names is None:
            sources = local if self.qualifier is None else visible
            tables = [
                str(table)
                for alias, (table, _) in sources.items()
                if self.qualifier in (None, alias)
            ]
            return [f"{self.label} over {', '.join(tables)}"] if tables else []
        return [
            f"{table}.{name}"
            for alias, (table, columns) in visible.items()
            if self.qualifier in (None, alias)
            for name in sorted(self.names)
            if name in columns
        ]


def _spine(node: Any) -> list[Any]:
    """The dotted parts of a path, left to right: ``o.doc.value(..)`` is ``[o, doc]``."""
    if isinstance(node, exp.Dot):
        last = [node.expression] if isinstance(node.expression, exp.Identifier) else []
        return _spine(node.this) + last
    if isinstance(node, exp.Column):
        return list(node.parts)
    if isinstance(node, exp.Identifier):
        return [node]
    if isinstance(node, exp.Paren | exp.Bracket):
        return _spine(node.this)
    return []


def _is_position(node: Any, dialect_name: str) -> bool:
    """``#2``, ``$2`` or ``$IDENTITY``: a column by position or by role."""
    if isinstance(node, exp.PositionalColumn):
        return True
    if isinstance(node, exp.Parameter):
        return dialect_name == "snowflake" and node.name.isdigit()
    return (
        dialect_name == "tsql"
        and isinstance(node, exp.Column)
        and node.name.casefold() in ("$identity", "$rowguid")
    )


def _alias_may_be_a_column(source: object, compiled: Compiled) -> bool:
    """Whether ``name.x``, with ``name`` this source, may still be a field of a column ``name``.

    ``SELECT ssn.x FROM users AS ssn`` reads the column ``ssn`` in DuckDB, so an alias chosen by
    the query never vouches for itself. A table's own name does, except where the engine falls
    back to the column and the policy's ``schema`` doesn't list the table's columns.
    """
    if compiled.dialect_name in _NO_PATH_DIALECTS:
        return False
    if not isinstance(source, exp.Table) or source.alias or not source.name:
        return True
    if compiled.dialect_name not in _FALLBACK_DIALECTS:
        return False
    if not isinstance(source.this, exp.Identifier):
        return True
    table = table_name(source, compiled.dialect)
    return not schema_columns(compiled.schema, table, compiled.default_schema)


def _is_plain_column(
    node: exp.Expression,
    sources: Mapping[str, object],
    seen: dict[tuple[str, bool], bool],
    compiled: Compiled,
) -> bool:
    """``source.column`` and nothing else: most of what a query holds, so it is settled first.

    ``t.$IDENTITY`` is not one: the name stands for whichever column has that role.
    """
    if not isinstance(node, exp.Column) or node.args.get("db") or node.name.startswith("$"):
        return False
    table = node.args.get("table")
    if not isinstance(table, exp.Identifier):
        return False
    key = (table.name, bool(table.args.get("quoted")))
    if key not in seen:
        name = norm(table, compiled.dialect)
        seen[key] = name in sources and not _alias_may_be_a_column(sources[name], compiled)
    return seen[key]


def _path_reads(
    node: exp.Expression, sources: Mapping[str, object], compiled: Compiled
) -> Iterator[IndirectRead]:
    label = node.sql(dialect=compiled.dialect_name)[:80]
    is_call = isinstance(node, exp.Dot) and not isinstance(node.expression, exp.Identifier)
    parts = _spine(node)
    if not is_call:
        parts = parts[:-1]  # the last part is the plain column or the field itself
    names = [norm(p, compiled.dialect) if isinstance(p, exp.Identifier) else "" for p in parts]
    # `db.table.column.field`: everything after the source is a column or a field of it.
    index = next((i for i, name in enumerate(names[:3]) if name in sources), None)
    if index is None:
        free, owned = names, []
    else:
        free, owned = names[:index], names[index + 1 :]
        # `doc.value(..)` may be a column `doc` even when a source has that name too.
        if (is_call and not owned) or _alias_may_be_a_column(sources[names[index]], compiled):
            yield IndirectRead(label, None, frozenset({names[index].casefold()}), True)
    for qualifier, found in ((None, free), (names[index] if index is not None else None, owned)):
        columns = frozenset(name.casefold() for name in found if name)
        if columns:
            yield IndirectRead(label, qualifier, columns, is_call)


def renames_columns(table: exp.Table) -> bool:
    """Whether the alias gives the table's columns new names, by position: ``t AS x(a, b)``."""
    alias = table.args.get("alias")
    return isinstance(alias, exp.TableAlias) and bool(alias.args.get("columns"))


def _is_plain_projection(node: exp.Expression) -> bool:
    return isinstance(node.parent, exp.Select) and node.arg_key == "expressions"


def indirect_reads(
    scope: Scope, sources: Mapping[str, object], compiled: Compiled
) -> list[IndirectRead]:
    """Every indirect read written in ``scope``; ``sources`` are the ones visible from it.

    ``SELECT *`` and ``SELECT t.*`` are not listed: each rule already handles them, and
    ``COUNT(*)`` reads no column.
    """
    names = {norm(alias, compiled.dialect): source for alias, source in sources.items()}
    found: list[IndirectRead] = []
    seen: dict[tuple[str, bool], bool] = {}
    for node in scope.walk():
        if not isinstance(node, _CANDIDATES) or _is_plain_column(node, names, seen, compiled):
            continue
        if isinstance(node, exp.Star):
            holder: Any = node.parent if isinstance(node.parent, exp.Column) else node
            if _is_plain_projection(holder) or isinstance(holder.parent, exp.Count | exp.Columns):
                continue
            table = holder.args.get("table") if holder is not node else None
            qualifier = norm(table, compiled.dialect) if table is not None else None
            around = holder.parent if isinstance(holder.parent, exp.Expression) else holder
            label = around.sql(dialect=compiled.dialect_name)[:80]
            found.append(IndirectRead(label, qualifier, None))
        elif isinstance(node, exp.Table) and renames_columns(node):
            label = node.sql(dialect=compiled.dialect_name)[:80]
            alias = norm(node.alias_or_name, compiled.dialect)
            found.append(IndirectRead(label, alias, None))
        elif _is_position(node, compiled.dialect_name):
            holder = node.parent if isinstance(node.parent, exp.Column) else node
            table = holder.args.get("table") if isinstance(holder, exp.Column) else None
            qualifier = norm(table, compiled.dialect) if table is not None else None
            label = holder.sql(dialect=compiled.dialect_name)[:80]
            found.append(IndirectRead(label, qualifier, None))
        elif (isinstance(node, exp.Dot) and not isinstance(node.parent, exp.Dot)) or (
            isinstance(node, exp.Column) and node.args.get("table")
        ):
            found.extend(_path_reads(node, names, compiled))
    return list(dict.fromkeys(found))
