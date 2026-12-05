"""A Vanna ``SqlRunner`` that only executes SQL sqlguardllm has made safe."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

import pandas as pd
from sqlguardllm import Guard
from vanna.capabilities.file_system import FileSystem
from vanna.capabilities.sql_runner import RunSqlToolArgs, SqlRunner
from vanna.core.tool import ToolContext
from vanna.tools import RunSqlTool


class SqlGuardRefusal(Exception):
    """The guard rejected the query. The message lists the violation codes and reasons.

    ``RunSqlTool`` returns it to the model as ``"Error executing query: <message>"`` with
    ``success=False``, so the model can rewrite the query.
    """

    def __init__(self, codes: list[str], reasons: list[str]) -> None:
        self.codes = codes
        self.reasons = reasons
        super().__init__(
            "Refused by the SQL firewall "
            f"[{', '.join(codes)}]: {'; '.join(reasons)}. Rewrite the query and try again."
        )


def user_context(context: ToolContext) -> Mapping[str, Any]:
    """Default trusted context: ``{user.id}`` and ``{user.<key>}`` from the Vanna user.

    The values come from the ``User`` your ``UserResolver`` authenticated (its ``metadata``),
    never from the model. The authenticated ``id`` always wins over a ``metadata["id"]``.
    """
    return {"user": {**context.user.metadata, "id": context.user.id}}


class GuardedSqlRunner(SqlRunner):
    """Checks every query with ``guard`` and hands only the rewritten SQL to ``runner``.

    A drop-in replacement for any Vanna ``SqlRunner``: wrap yours and pass it to ``RunSqlTool``.
    ``context_fn`` builds the guard context from the tool context (the authenticated user).
    """

    def __init__(
        self,
        runner: SqlRunner,
        guard: Guard,
        context_fn: Callable[[ToolContext], Mapping[str, Any]] = user_context,
    ) -> None:
        self.runner = runner
        self.guard = guard
        self.context_fn = context_fn

    async def run_sql(self, args: RunSqlToolArgs, context: ToolContext) -> pd.DataFrame:
        result = self.guard.check(args.sql, self.context_fn(context))
        if not result.ok or result.sql is None:
            raise SqlGuardRefusal(
                [v.code.value for v in result.violations],
                [v.message for v in result.violations],
            )
        return await self.runner.run_sql(RunSqlToolArgs(sql=result.sql), context)


def guarded_run_sql_tool(
    runner: SqlRunner,
    guard: Guard,
    context_fn: Callable[[ToolContext], Mapping[str, Any]] = user_context,
    *,
    file_system: FileSystem | None = None,
    custom_tool_name: str | None = None,
    custom_tool_description: str | None = None,
) -> RunSqlTool:
    """Build Vanna's own ``RunSqlTool`` on top of a ``GuardedSqlRunner``."""
    return RunSqlTool(
        sql_runner=GuardedSqlRunner(runner, guard, context_fn),
        file_system=file_system,
        custom_tool_name=custom_tool_name,
        custom_tool_description=custom_tool_description,
    )
