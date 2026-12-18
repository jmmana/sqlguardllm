"""One answer, shared by every rule, to whether a bare name can denote a whole row."""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from sqlguardllm._names import TableName, find

# Dialects verified, against the real engine, to have NO whole-row references: a bare name equal
# to a table or alias is the column of that name, or the query fails ("no such column"). Fail
# closed: every other dialect (postgres, duckdb, bigquery, unknown) keeps the whole-row refusal.
# Only a name equal to the real table name is exempt; an alias stays refused.
# A dialect joins this set only with a real-engine verification (tests/test_whole_row_reference.py).
NO_WHOLE_ROW_DIALECTS = frozenset({"sqlite"})


def schema_columns(
    schema: Mapping[TableName, Iterable[str]], table: TableName, default_schema: str | None
) -> tuple[str, ...]:
    """The columns ``Policy.schema`` lists for ``table`` (empty when it is not listed)."""
    entry = find(schema.keys(), table, default_schema)
    return tuple(schema[entry]) if entry is not None else ()


def may_be_whole_row(
    name: str, dialect_name: str, columns: Iterable[str] = (), *, table: str | None = None
) -> bool:
    """Whether the bare ``name`` may denote a whole row of ``table`` (``None``: an alias)."""
    if name.casefold() in {column.casefold() for column in columns}:
        return False
    is_table_name = table is not None and name.casefold() == table.casefold()
    return not (is_table_name and dialect_name in NO_WHOLE_ROW_DIALECTS)
