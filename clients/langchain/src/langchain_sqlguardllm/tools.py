"""A LangChain tool that only runs SQL sqlguardllm has made safe."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from langchain_core.tools import BaseTool, StructuredTool
from sqlalchemy.engine import Engine
from sqlguardllm import Guard, GuardViolation

_DEFAULT_DESCRIPTION = (
    "Run a read-only SQL query and return the rows. If the query is rejected, the "
    "error says why: rewrite the query and try again."
)
_GENERIC_ERROR = "Error: the query could not be executed."


def sql_query_tool(
    guard: Guard,
    execute: Callable[[str], Any],
    context_fn: Callable[[], Mapping[str, Any]],
    *,
    name: str = "sql_db_query",
    description: str | None = None,
) -> BaseTool:
    """Build a tool that runs ``execute`` only on SQL returned by ``guard.enforce``.

    ``execute`` should use a read-only connection. A rejected query is returned as
    ``"Error: <reasons>"`` so the model can repair it; any other failure of ``execute`` is
    returned as a generic error without internals.
    """

    def run(query: str) -> str:
        try:
            safe_sql = guard.enforce(query, context_fn())
        except GuardViolation as exc:
            return f"Error: {exc}"
        try:
            return repr(execute(safe_sql))
        except Exception:  # noqa: BLE001 - the model must never see driver internals
            return _GENERIC_ERROR

    return StructuredTool.from_function(
        func=run,
        name=name,
        description=description or _DEFAULT_DESCRIPTION,
    )


def sqlalchemy_executor(
    engine: Engine, *, read_only: bool = True
) -> Callable[[str], list[tuple[Any, ...]]]:
    """Return an ``execute`` callable for a SQLAlchemy engine.

    Each call opens its own connection and runs the SQL with ``exec_driver_sql`` inside a
    transaction that is always rolled back, so nothing is ever committed.
    """

    def execute(sql: str) -> list[tuple[Any, ...]]:
        with engine.connect() as conn:
            if read_only:
                conn = conn.execution_options(postgresql_readonly=True)
            trans = conn.begin()
            try:
                result = conn.exec_driver_sql(sql)
                rows = [tuple(row) for row in result.fetchall()] if result.returns_rows else []
            finally:
                trans.rollback()
            return rows

    return execute
