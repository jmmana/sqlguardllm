"""Rule 4: every physical table must be allowlisted; table functions are rejected.

A row source is a table, a subquery, or a function. A function that only spreads its own arguments
into rows (``unnest``, ``OPENJSON``, ``FLATTEN``) is fine next to an allowed table. Any other one
can read whatever its author or the engine lets it read, so it is refused wherever it appears:
``FROM fn()``, ``LATERAL fn()``, ``CROSS APPLY fn()`` and ``TABLE(fn())``.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlglot import exp
from sqlglot.optimizer.scope import Scope

from sqlguardllm._compiled import Compiled
from sqlguardllm._names import TableName, find, table_name
from sqlguardllm.messages import violation
from sqlguardllm.result import Violation, ViolationCode
from sqlguardllm.rules.functions import function_names

_DUAL_DIALECTS = frozenset({"oracle", "mysql"})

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
# The schema of the engine's own functions; under any other one the function is somebody else's.
_BUILTIN_SCHEMAS = frozenset({"pg_catalog"})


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
                continue  # a CTE or derived table: its own scope is checked separately
            if not isinstance(table.this, exp.Identifier):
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
            if (
                compiled.tables is not None
                and find(compiled.tables, name, compiled.default_schema) is None
            ):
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

    return refs, violations
