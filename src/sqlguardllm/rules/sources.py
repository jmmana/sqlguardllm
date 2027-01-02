"""Rule 4: every physical table must be allowlisted; most table functions are rejected.

A row source is a table, a subquery, or a function. A function that only spreads its own arguments
into rows (``unnest``, ``OPENJSON``, ``FLATTEN``) is fine, and the column rules check those
arguments. Any other one can read whatever its author or the engine lets it read, so it is refused
wherever it appears: ``FROM fn()``, ``LATERAL fn()``, ``CROSS APPLY fn()`` and ``TABLE(fn())``.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import cast

from sqlglot import exp
from sqlglot.errors import OptimizeError
from sqlglot.optimizer.scope import Scope

from sqlguardllm._compiled import Compiled
from sqlguardllm._names import TableName, find, norm, table_name
from sqlguardllm.messages import violation
from sqlguardllm.result import Violation, ViolationCode
from sqlguardllm.rules.functions import function_names

_DUAL_DIALECTS = frozenset({"oracle", "mysql", "mariadb"})

# Functions that build their rows only from their arguments. The first set holds the sqlglot class
# of the calls it parses into one; the second, the names of the calls it leaves as written.
_ROW_NODES = frozenset(
    {
        "Explode",  # also FLATTEN, and POSEXPLODE as a subclass
        "GenerateSeries",
        "Generator",
        "Inline",
        "JSONTable",
        "OpenJSON",
        "SplitToTable",
        "Stack",
        "StrtokSplitToTable",
        "Unnest",
        "XMLTable",
    }
)
_ROW_FUNCTIONS = frozenset(
    {
        # PostgreSQL
        "generate_subscripts",
        "json_array_elements",
        "json_array_elements_text",
        "json_each",
        "json_each_text",
        "json_object_keys",
        "json_populate_record",
        "json_populate_recordset",
        "json_to_record",
        "json_to_recordset",
        "jsonb_array_elements",
        "jsonb_array_elements_text",
        "jsonb_each",
        "jsonb_each_text",
        "jsonb_object_keys",
        "jsonb_path_query",
        "jsonb_path_query_tz",
        "jsonb_populate_record",
        "jsonb_populate_recordset",
        "jsonb_to_record",
        "jsonb_to_recordset",
        "regexp_matches",
        "regexp_split_to_table",
        "string_to_table",
        # SQL Server
        "string_split",
        # Spark, Databricks and Hive
        "explode_outer",
        "flatten",
        "generator",
        "inline",
        "inline_outer",
        "json_tuple",
        "parse_url_tuple",
        "posexplode",
        "posexplode_outer",
        "range",
        "split_to_table",
        "stack",
        "strtok_split_to_table",
        "variant_explode",
        "variant_explode_outer",
        # DuckDB and SQLite
        "json_tree",
        # The same calls, for a sqlglot version that leaves them as written
        "explode",
        "generate_series",
        "json_table",
        "openjson",
        "unnest",
        "xmltable",
    }
)
# The ones each engine has built in and that may be written as a table: ``FROM generate_series()``.
_JSON_TABLE = {"json_table": "JSONTable"}
_FROM_FUNCTIONS: dict[str, dict[str, str]] = {
    "postgres": {
        "generate_series": "GenerateSeries",
        "unnest": "Unnest",
        **dict.fromkeys(
            [
                "generate_subscripts", "json_array_elements", "json_array_elements_text",
                "json_each", "json_each_text", "json_object_keys", "json_to_record",
                "json_to_recordset", "jsonb_array_elements", "jsonb_array_elements_text",
                "jsonb_each", "jsonb_each_text", "jsonb_object_keys", "jsonb_path_query",
                "jsonb_path_query_tz", "jsonb_to_record", "jsonb_to_recordset", "regexp_matches",
                "regexp_split_to_table", "string_to_table",
            ],
            "",
        ),
    },
    "tsql": {"generate_series": "GenerateSeries", "openjson": "OpenJSON", "string_split": ""},
    "mysql": _JSON_TABLE,
    "mariadb": _JSON_TABLE,
    "oracle": _JSON_TABLE,
}  # fmt: skip
# Engines without the word ``RECURSIVE``: a ``WITH`` query that names itself is recursive.
_IMPLICIT_RECURSION = frozenset({"oracle", "tsql"})
# The schema of the engine's own functions; under any other one the function is somebody else's.
_BUILTIN_SCHEMAS = frozenset({"pg_catalog"})


# How each engine reads the same text written with and without quotes.
_SAME_NAME_QUOTED = frozenset(
    {"bigquery", "clickhouse", "databricks", "duckdb", "hive", "mariadb", "mysql", "spark",
     "spark2", "sqlite", "tsql"}
)  # fmt: skip
_FOLDS: dict[str, Callable[[str], str]] = {
    "oracle": str.upper,
    "postgres": str.lower,
    "redshift": str.lower,
    "snowflake": str.upper,
}


def scope_sources(scope: Scope) -> list[exp.Table | Scope]:
    """The sources a scope selects from. Never raises when two of them share an alias."""
    try:
        return [source for _, source in scope.selected_sources.values()]
    except OptimizeError:  # such a query is rejected, or is describing a rejected one
        return list(scope.sources.values())


@dataclass(frozen=True)
class PhysicalRef:
    """A reference to an allowlisted physical table, in the scope where it appears."""

    table: exp.Table
    name: TableName
    scope: Scope


def _only_spreads_arguments(node: object, compiled: Compiled) -> bool:
    """Whether a row source reads nothing but its own arguments."""
    if isinstance(node, exp.Alias | exp.Paren):
        return _only_spreads_arguments(node.this, compiled)
    if isinstance(node, exp.Dot):
        call = node.expression
        if isinstance(call, exp.Anonymous) and call.name.lower() == "nodes":
            # SQL Server: `xml_column.nodes('/path')`, whose only argument is always a literal.
            path = call.expressions
            return (
                compiled.dialect_name == "tsql"
                and len(path) == 1
                and (path[0].is_string or isinstance(path[0], exp.National))
            )
        schema = node.this.name.lower() if isinstance(node.this, exp.Identifier) else ""
        return schema in _BUILTIN_SCHEMAS and _only_spreads_arguments(call, compiled)
    if isinstance(node, exp.Anonymous):
        name = node.name.lower()
        if name == "table" and len(node.expressions) == 1:  # Oracle: TABLE(nested_table_column)
            inner = node.expressions[0]
            return isinstance(inner, exp.Column) or _only_spreads_arguments(inner, compiled)
        return name in _ROW_FUNCTIONS
    return any(cls.__name__ in _ROW_NODES for cls in type(node).__mro__)


def _spreads_arguments_as_table(table: exp.Table, compiled: Compiled) -> bool:
    """Whether ``FROM fn(...)`` is a built-in of this engine that reads only its arguments."""
    functions = _FROM_FUNCTIONS.get(compiled.dialect_name, {})
    schema = table.args.get("db")
    if table.args.get("catalog") or (
        schema is not None and not (schema.name in _BUILTIN_SCHEMAS and functions)
    ):
        return False
    call = table.this
    if isinstance(call, exp.Anonymous):
        written = call.this
        if isinstance(written, exp.Identifier) and written.quoted and written.name not in functions:
            return False  # a quoted name in other letters is somebody else's function
        return call.name.lower() in functions
    return any(cls.__name__ in functions.values() for cls in type(call).__mro__)


def _is_allowlisted(node: exp.Expression, compiled: Compiled) -> bool:
    """Whether the policy names this function in ``allowed_functions`` (allowlist mode)."""
    call = node.expression if isinstance(node, exp.Dot) else node
    return (
        compiled.allowed is not None
        and isinstance(call, exp.Func)
        and bool(function_names(call, compiled.dialect_name) & compiled.allowed)
    )


def _refused_row_sources(root: exp.Expression, compiled: Compiled) -> list[str]:
    """Row sources that are neither a table, a subquery nor a function safe to use as one."""
    refused: list[str] = []
    for node in root.find_all(exp.Lateral, exp.TableFromRows):
        inner = node.this
        if isinstance(inner, exp.Subquery | exp.Query | exp.Values):
            continue  # its own scope is checked
        if _only_spreads_arguments(inner, compiled):
            continue
        if isinstance(inner, exp.Expression) and _is_allowlisted(inner, compiled):
            continue
        shown = inner if isinstance(inner, exp.Expression) else node
        refused.append(shown.sql(dialect=compiled.dialect_name)[:80])
    return refused


def _same_name(one: exp.Identifier, other: exp.Identifier, dialect_name: str) -> bool:
    """Whether the engine surely reads both identifiers as one name; in doubt, it does not."""
    if one.this != other.this:
        return False
    if one.quoted == other.quoted or dialect_name in _SAME_NAME_QUOTED:
        return True
    fold = _FOLDS.get(dialect_name)
    return fold is not None and fold(one.this) == one.this


# SQL Server hints, among the ones that lock nothing, that are also accepted without WITH.
_BARE_HINTS = frozenset({"NOLOCK", "NOWAIT", "READCOMMITTED", "READPAST", "READUNCOMMITTED"})


def _bare_hints(items: list[exp.Expression]) -> list[exp.Expression]:
    """``items`` as hints, or nothing when one of them is something else."""
    names = []
    for item in items:
        name = item.this if isinstance(item, exp.Column) and len(item.parts) == 1 else item
        if not isinstance(name, exp.Identifier) or name.args.get("quoted"):
            return []
        if name.name.upper() not in _BARE_HINTS:
            return []
        names.append(exp.var(name.name.upper()))
    return list(names)


def read_bare_hints(root: exp.Expression, dialect_name: str) -> None:
    """Read ``FROM t (NOLOCK)`` and ``FROM t x (NOLOCK)`` as SQL Server does: as a hint.

    The oldest sqlglot we support reads a function and a list of columns. There, no column can be
    in scope for the argument, so the name can only be the hint. The table is then checked as any.
    """
    if dialect_name != "tsql":
        return
    for table in list(root.find_all(exp.Table)):
        called, alias = table.this, table.args.get("alias")
        if isinstance(called, exp.Anonymous):
            hints = _bare_hints(called.expressions)
            if hints:
                name = called.this
                table.set(
                    "this", name if isinstance(name, exp.Identifier) else exp.to_identifier(name)
                )
        elif isinstance(called, exp.Identifier) and isinstance(alias, exp.TableAlias):
            hints = _bare_hints(alias.args.get("columns") or [])
            if hints:
                alias.set("columns", None)
        else:
            continue
        if hints:
            table.append("hints", exp.WithTableHint(expressions=hints))


def mark_recursion(root: exp.Expression, dialect_name: str) -> list[exp.With]:
    """Mark the ``WITH`` queries that SQL Server and Oracle run as recursive.

    Only a union that reads its own unqualified name, written the same way. Any other reference
    to that name stays what it was for the rules: a table. Returns the ones it marked: the mark
    is for the rules, and Oracle does not take the word.
    """
    marked: list[exp.With] = []
    if dialect_name not in _IMPLICIT_RECURSION:
        return marked
    for with_ in root.find_all(exp.With):
        for cte in with_.expressions:
            alias = cte.args.get("alias")
            if not isinstance(cte.this, exp.Union) or not isinstance(alias, exp.TableAlias):
                continue
            if any(
                isinstance(table.this, exp.Identifier)
                and not table.args.get("db")
                and _same_name(alias.this, table.this, dialect_name)
                for table in cte.this.find_all(exp.Table)
            ):
                with_.set("recursive", True)
                marked.append(with_)
    return marked


def _is_cte_reference(table: exp.Table, dialect_name: str) -> bool:
    """Whether ``table`` names a ``WITH`` query visible where it appears.

    sqlglot matches sources by their text alone, which is not enough to skip a table: a name
    that is not surely a ``WITH`` query may be a real table.
    """
    name = table.this
    if not isinstance(name, exp.Identifier) or table.args.get("db") or table.args.get("catalog"):
        return False
    return is_cte_name(name, table, dialect_name)


def is_cte_name(name: exp.Identifier, where: exp.Expression, dialect_name: str) -> bool:
    """Whether ``name``, written at the node ``where``, is surely a ``WITH`` query."""
    node = where
    while node.parent is not None:
        parent = cast(exp.Expression, node.parent)
        visible: list[exp.Expression] = []
        if isinstance(node, exp.CTE) and isinstance(parent, exp.With):
            # An earlier query of the same WITH, or itself when recursive.
            end = parent.expressions.index(node) + bool(parent.args.get("recursive"))
            visible = parent.expressions[:end]
        elif not isinstance(node, exp.With):
            with_ = parent.args.get("with_") or parent.args.get("with")
            visible = with_.expressions if isinstance(with_, exp.With) else []
        for cte in visible:
            alias = cte.args.get("alias")
            if isinstance(alias, exp.TableAlias) and _same_name(alias.this, name, dialect_name):
                return True
        node = parent
    return False


_FILE_NAME = re.compile(
    r"[/\\\\*?]|\.(csv|tsv|txt|json|jsonl|ndjson|parquet|xlsx|db|duckdb|sqlite|gz|zst)$",
    re.IGNORECASE,
)


def protected_columns(name: TableName, compiled: Compiled) -> set[str]:
    """The case-folded hidden, masked and untrusted columns of a table."""
    columns: set[str] = set()
    for entries in (compiled.hidden, compiled.masked, compiled.untrusted):
        entry = find(entries.keys(), name, compiled.default_schema)
        if entry is not None:
            columns.update(column.casefold() for column in entries[entry])
    return columns


def _correlated_nodes(select: exp.Expression) -> Iterator[exp.Expression]:
    """``select`` and everything inside it that can see its sources.

    A subquery in ``FROM`` or ``JOIN`` can't, so only the node itself is listed.
    """
    pending = [select]
    while pending:
        node = pending.pop()
        yield node
        if (
            node is not select
            and isinstance(node, exp.Subquery)
            and isinstance(node.parent, exp.From | exp.Join)
            and node.arg_key == "this"
        ):
            continue
        pending.extend(node.iter_expressions())


def _source_name(node: exp.Expression) -> str | None:
    """The name a row source is referred to by, or ``None`` when the node is not one."""
    if isinstance(node, exp.CTE):
        return None
    alias = node.args.get("alias")
    if isinstance(alias, exp.TableAlias) and alias.this is not None:
        return str(alias.this.name)
    return node.name if isinstance(node, exp.Table) else None


def _may_read(select: exp.Expression, key: str, columns: set[str]) -> bool:
    """Whether a protected column of the source ``key`` may be referred to inside ``select``."""
    return any(
        column.name.casefold() in columns and column.table.casefold() in ("", key)
        for column in select.find_all(exp.Column)
    )


def _shared_names(refs: list[PhysicalRef], compiled: Compiled) -> list[str]:
    """Protected tables whose name also stands for something else where it can be seen.

    Column rules find a source by its name, and some engines look for a column in every source
    of that name, so a protected table needs a name of its own.
    """
    found: list[str] = []
    for ref in refs:
        columns = protected_columns(ref.name, compiled)
        select = ref.table.find_ancestor(exp.Select)
        if not columns or select is None:
            continue
        written = ref.table.alias_or_name
        key = written.casefold()
        same_table = {id(other.table) for other in refs if other.name == ref.name}
        for node in _correlated_nodes(select):
            if isinstance(node, exp.Column):
                qualifier = node.args.get("table")
                if (
                    isinstance(qualifier, exp.Identifier)
                    and qualifier.name.casefold() == key
                    and node.name.casefold() in columns
                    and norm(qualifier, compiled.dialect)
                    != norm(_name_identifier(ref.table), compiled.dialect)
                ):
                    found.append(f"{ref.name}.{node.name}")
                continue
            other = _source_name(node)
            if other is None or other.casefold() != key or id(node) in same_table:
                continue
            # Deeper down, the other source only matters if a protected column is read there.
            inner = node.find_ancestor(exp.Select)
            if inner is select or inner is None or _may_read(inner, key, columns):
                found.append(f"{ref.name} (the name {written} stands for another source too)")
    return found


def _name_identifier(table: exp.Table) -> exp.Identifier:
    """The identifier a table is referred to by: its alias, or its own name."""
    alias = table.args.get("alias")
    if isinstance(alias, exp.TableAlias) and isinstance(alias.this, exp.Identifier):
        return alias.this
    return cast(exp.Identifier, table.this)


def collect_sources(
    root: exp.Expression, scopes: list[Scope], compiled: Compiled
) -> tuple[list[PhysicalRef], list[Violation]]:
    """Classify every table reference: CTE, derived table, allowed table, or violation."""
    lang = compiled.language
    refs: list[PhysicalRef] = []
    violations: list[Violation] = []
    handled: set[int] = set()

    for scope in scopes:
        for table in scope.tables:
            handled.add(id(table))
            source = scope.sources.get(table.alias_or_name)
            if isinstance(source, Scope):
                # A WITH query is checked in its own scope. Anything else under that name
                # hides a table from the rules, so it is refused.
                if not _is_cte_reference(table, compiled.dialect_name):
                    written = table.sql(dialect=compiled.dialect_name)[:80]
                    detail = f"{written} (ambiguous name)"
                    violations.append(violation(ViolationCode.TABLE_NOT_ALLOWED, detail, lang))
                continue
            if not isinstance(table.this, exp.Identifier):
                if _spreads_arguments_as_table(table, compiled):
                    continue
                shown = table.this if isinstance(table.this, exp.Expression) else table
                fragment = shown.sql(dialect=compiled.dialect_name)[:80]
                violations.append(violation(ViolationCode.TABLE_NOT_ALLOWED, fragment, lang))
                continue
            name = table_name(table, compiled.dialect)
            if (
                name.name.lower() == "dual"
                and name.db is None
                and compiled.dialect_name in _DUAL_DIALECTS
            ):
                continue
            if name == TableName("DUMMY") and compiled.dialect_name == "hana":
                continue  # HANA's one-row table
            if (
                compiled.tables is not None
                and find(compiled.tables, name, compiled.default_schema) is None
            ):
                violations.append(violation(ViolationCode.TABLE_NOT_ALLOWED, str(name), lang))
                continue
            # Without an allowlist: DuckDB opens the file when no table has that name.
            is_file = compiled.dialect_name == "duckdb" and _FILE_NAME.search(str(name))
            if compiled.tables is None and is_file:
                violations.append(violation(ViolationCode.TABLE_NOT_ALLOWED, str(name), lang))
                continue
            refs.append(PhysicalRef(table=table, name=name, scope=scope))

    # Fail closed: any table node the scope analysis didn't classify is rejected.
    for table in root.find_all(exp.Table):
        if id(table) not in handled:
            fragment = table.sql(dialect=compiled.dialect_name)[:80]
            violations.append(violation(ViolationCode.TABLE_NOT_ALLOWED, fragment, lang))

    for fragment in _refused_row_sources(root, compiled):
        violations.append(violation(ViolationCode.TABLE_NOT_ALLOWED, fragment, lang))

    for detail in _shared_names(refs, compiled):
        violations.append(violation(ViolationCode.HIDDEN_COLUMN, detail, lang))

    return refs, violations
