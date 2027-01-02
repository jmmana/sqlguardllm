"""Reads that reach a column without naming it the usual way, shared by every column rule.

A rule that only looks at ``table.column`` misses other ways to read a column:

- a star inside an expression: ``to_jsonb(o.*)``, ``(o.*)::text``, ``OBJECT_CONSTRUCT(*)``;
- a path or a method through the column: ``o.address.city``, ``o.doc.value('(/a)[1]', 'int')``;
- a position or an engine alias: ``$2`` (Snowflake), ``#2`` (DuckDB), ``$IDENTITY`` (SQL Server);
- a table alias that renames the columns: ``users AS u(a, b, c)``, where ``c`` may be any of them;
- a function written as a column: PostgreSQL runs ``u.to_jsonb`` as ``to_jsonb(u)``;
- another spelling that the engine takes for the same name: ``émail`` in MySQL.

``indirect_reads`` lists them for one scope. Each rule decides what to do with them.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Container, Iterable, Iterator, Mapping
from dataclasses import dataclass
from typing import Any, cast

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

# PostgreSQL reads `t.f` as `f(t)` when `t` has no column `f`. These take a whole row and return it,
# or what it says. https://www.postgresql.org/docs/current/rowtypes.html#ROWTYPES-USAGE
FUNCTION_AS_COLUMN_DIALECTS = frozenset({"postgres", "redshift", "materialize", "risingwave"})
ROW_FUNCTIONS = frozenset(
    {
        "to_json",
        "to_jsonb",
        "row_to_json",
        "json_build_array",
        "jsonb_build_array",
        "json_agg",
        "jsonb_agg",
        "json_agg_strict",
        "jsonb_agg_strict",
        "array_agg",
        "array_to_json",
        "any_value",
        "min",
        "max",
        "concat",
        "hstore",
        "quote_literal",
        "quote_nullable",
        "record_out",
        "record_send",
        "hash_record",
        "st_asgeojson",
        "st_asmvt",
    }
)
_POSTGRES_SYSTEM_COLUMNS = frozenset({"ctid", "xmin", "xmax", "cmin", "cmax", "tableoid", "oid"})
# Another name for the integer primary key, whatever it is called.
_SQLITE_ROWID = frozenset({"rowid", "_rowid_", "oid"})
# Their collations can take two spellings for one name, by accent or by width.
_LOOSE_NAME_DIALECTS = frozenset({"tsql", "mysql", "mariadb"})


def _loose(name: str) -> str:
    """``name`` without case, accents, width or final blanks."""
    plain = unicodedata.normalize("NFKD", unicodedata.normalize("NFKD", name).casefold())
    kept = "".join(c for c in plain if not unicodedata.combining(c))
    return kept.replace("\u0131", "i").rstrip()


@dataclass(frozen=True)
class IndirectRead:
    """One indirect read, tied to a source (``qualifier``) or to any source in reach (``None``)."""

    label: str
    qualifier: str | None
    names: frozenset[str] | None  # case-folded columns it may read; None: the whole row
    is_guess: bool = False  # the names may be a schema, a package or an alias, not a column
    is_loose: bool = False  # the names are compared without accents or width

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
        if self.is_loose:
            return [
                f"{table}.{column}"
                for alias, (table, columns) in visible.items()
                if self.qualifier in (None, alias)
                for column in cast(Iterable[str], columns)
                if _loose(column) in self.names
            ]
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


def has_loose_names(compiled: Compiled) -> bool:
    return any(
        _loose(column) != column.casefold()
        for entries in (compiled.hidden, compiled.masked, compiled.untrusted)
        for columns in entries.values()
        for column in columns
    )


def named_otherwise(
    node: exp.Column, sources: Mapping[str, object], compiled: Compiled, loose_policy: bool
) -> IndirectRead | None:
    """A column whose name stands for something else in this engine."""
    dialect_name = compiled.dialect_name
    if not isinstance(node.this, exp.Identifier):
        return None
    table = node.args.get("table")
    qualifier = norm(table, compiled.dialect) if isinstance(table, exp.Identifier) else None
    name = norm(node.this, compiled.dialect)
    key = name.casefold()

    def whole_row() -> IndirectRead:
        return IndirectRead(node.sql(dialect=dialect_name)[:80], qualifier, None)

    if dialect_name in _LOOSE_NAME_DIALECTS:
        if dialect_name == "tsql" and key in ("identitycol", "rowguidcol"):
            return whole_row()
        loose = _loose(name)
        if loose == key and not loose_policy:
            return None
        label = node.sql(dialect=dialect_name)[:80]
        return IndirectRead(label, qualifier, frozenset({loose}), is_loose=True)
    if dialect_name == "sqlite":
        return whole_row() if key in _SQLITE_ROWID else None
    if dialect_name in FUNCTION_AS_COLUMN_DIALECTS and qualifier is not None:
        source = sources.get(qualifier)
        if not isinstance(source, exp.Table) or not isinstance(source.this, exp.Identifier):
            return None
        listed = {
            column.casefold()
            for column in schema_columns(
                compiled.schema, table_name(source, compiled.dialect), compiled.default_schema
            )
        }
        if key in listed or key in _POSTGRES_SYSTEM_COLUMNS:
            return None
        # With the real columns at hand, any other name can only be a function.
        return whole_row() if listed or key in ROW_FUNCTIONS else None
    return None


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
    renames = compiled.dialect_name in (
        _LOOSE_NAME_DIALECTS | FUNCTION_AS_COLUMN_DIALECTS | {"sqlite"}
    )
    loose_policy = compiled.dialect_name in _LOOSE_NAME_DIALECTS and has_loose_names(compiled)
    for node in scope.walk():
        if renames and isinstance(node, exp.Column):
            other = named_otherwise(node, names, compiled, loose_policy)
            if other is not None:
                found.append(other)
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
