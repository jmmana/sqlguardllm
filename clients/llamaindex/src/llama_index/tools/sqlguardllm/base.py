"""A LlamaIndex ``SQLDatabase`` and tool spec that only run SQL sqlguardllm made safe."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from llama_index.core import SQLDatabase
from llama_index.core.tools.tool_spec.base import BaseToolSpec

from sqlguardllm import Guard, GuardViolation, Policy, Violation


class QueryRefused(GuardViolation):
    """A query the guard rejected; the message carries the violation codes and reasons."""

    def __init__(self, violations: tuple[Violation, ...]) -> None:
        super().__init__(violations)
        detail = "; ".join(f"[{v.code.value}] {v.message}" for v in violations)
        self.args = (f"Query refused: {detail}",)

    def __str__(self) -> str:
        return str(self.args[0])


def _hidden(policy: Policy, table: str) -> set[str]:
    prefix = f"{table.lower()}."
    return {
        c.lower()[len(prefix) :]
        for c in policy.hidden_columns or ()
        if c.lower().startswith(prefix)
    }


class GuardedSQLDatabase(SQLDatabase):
    """A ``SQLDatabase`` whose ``run_sql`` only executes SQL rewritten by sqlguardllm.

    Drop-in for ``NLSQLTableQueryEngine`` and ``SQLTableRetrieverQueryEngine``. A rejected
    query raises ``QueryRefused`` (a ``GuardViolation``); the engines turn it into an
    ``"Error: ..."`` answer. The context comes from ``context_fn``, supplied by the
    application, never by the model. Hidden columns are left out of the schema text.

    ``sample_rows_in_table_info`` must be 0 and ``schema=`` is not supported: sample rows are
    read outside ``run_sql``, and ``schema`` makes LlamaIndex edit SQL after it was checked.
    Use the policy's ``default_schema`` instead.
    """

    def __init__(
        self,
        engine: Any,
        *,
        guard: Guard,
        context_fn: Callable[[], Mapping[str, Any]],
        **kwargs: Any,
    ) -> None:
        if kwargs.get("schema"):
            raise ValueError("GuardedSQLDatabase does not support schema=; use default_schema")
        if kwargs.get("sample_rows_in_table_info", 0) != 0:
            raise ValueError("GuardedSQLDatabase requires sample_rows_in_table_info=0")
        kwargs["sample_rows_in_table_info"] = 0
        if not kwargs.get("include_tables") and not kwargs.get("ignore_tables"):
            kwargs["include_tables"] = sorted(guard.policy.tables or ()) or None
        super().__init__(engine, **kwargs)
        self.guard = guard
        self.context_fn = context_fn

    def run_sql(self, command: str) -> tuple[str, dict[str, Any]]:
        result = self.guard.check(command, self.context_fn())
        if not result.ok or result.sql is None:
            raise QueryRefused(tuple(result.violations))
        return super().run_sql(result.sql)

    def insert_into_table(self, table_name: str, data: dict[str, Any]) -> None:
        """Refused: ``SQLDatabase`` would write without going through the guard."""
        raise PermissionError(
            "GuardedSQLDatabase is read-only: insert_into_table bypasses the guard"
        )

    def get_table_columns(self, table_name: str) -> list[Any]:
        hidden = _hidden(self.guard.policy, table_name)
        return [c for c in super().get_table_columns(table_name) if c["name"].lower() not in hidden]

    def get_single_table_info(self, table_name: str) -> str:
        cols = [f"{c['name']} ({c['type']!s})" for c in self.get_table_columns(table_name)]
        return f"Table '{table_name}' has columns: {', '.join(cols)}."


class SQLGuardToolSpec(BaseToolSpec):
    """Agent tools ``run_sql``, ``list_tables`` and ``describe_table`` behind a guard."""

    spec_functions: list[str | tuple[str, str]] = ["run_sql", "list_tables", "describe_table"]  # noqa: RUF012

    def __init__(self, database: GuardedSQLDatabase) -> None:
        self.database = database

    def run_sql(self, query: str) -> str:
        """Run one read-only SQL query on the allowed tables and return the rows.

        If the query is refused, the answer says why: rewrite it and try again.
        """
        try:
            return self.database.run_sql(query)[0]
        except QueryRefused as exc:
            return f"Error: {exc}"
        except Exception:  # noqa: BLE001 - the model must never see driver internals
            return "Error: the query could not be executed."

    def list_tables(self) -> str:
        """List the tables you may query."""
        return ", ".join(sorted(self.database.get_usable_table_names()))

    def describe_table(self, table_name: str) -> str:
        """Describe the visible columns of one allowed table."""
        if table_name not in set(self.database.get_usable_table_names()):
            return f"Error: unknown table {table_name!r}. Use list_tables."
        return self.database.get_single_table_info(table_name)
