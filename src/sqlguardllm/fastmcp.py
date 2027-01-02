"""The guard inside any FastMCP server: every SQL query is checked before its tool runs.

Experimental: not covered by the 1.x stability guarantee (see docs/STABILITY.md); it may change in
a minor release.

In your own server::

    mcp.add_middleware(SqlGuardMiddleware(guard, {"run_query": "query"}))

In a server that loads middleware by module name, such as mcp-clickhouse, without code::

    MCP_MIDDLEWARE_MODULE=sqlguardllm.fastmcp
    SQLGUARD_POLICY=policy.yaml
    SQLGUARD_MAP=map.yaml

It is denied by default: a tool that is not named is hidden and refused, and so are the resources
and the prompts of the server.
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any

from fastmcp.exceptions import NotFoundError, ToolError
from fastmcp.server.middleware import Middleware

from sqlguardllm._db_errors import without_values
from sqlguardllm.guard import Guard
from sqlguardllm.policy import Policy
from sqlguardllm.proxy import ProxyConfigError, ProxyMap, load_map, sql_like_names, violation_text

__all__ = ["SqlGuardMiddleware", "setup_middleware"]

logger = logging.getLogger("sqlguardllm")

Context = Mapping[str, Any] | Callable[[], Mapping[str, Any]]


class SqlGuardMiddleware(Middleware):
    """Checks the SQL of the named tools and gives them the rewritten query."""

    def __init__(
        self,
        guard: Guard,
        sql_tools: Mapping[str, str],
        *,
        allow: Iterable[str] = (),
        context: Context | None = None,
    ) -> None:
        """Name the tools of the server.

        Args:
            guard: The guard with your policy.
            sql_tools: Each tool that runs SQL, and the argument that holds it.
            allow: Tools that run untouched. They must not accept SQL: a call that carries an
                argument such as ``sql`` or ``query`` is refused.
            context: The values of the row filters, or a function that gives them on each call,
                such as one that reads the signed-in user with ``get_access_token()``.

        Raises:
            ProxyConfigError: If the tools are not valid, or the policy needs to follow what a
                session has read, which only ``sqlguardllm mcp`` does.
        """
        if guard.policy.sensitive_tables or guard.policy.untrusted_columns:
            raise ProxyConfigError(
                "the policy sets sensitive_tables or untrusted_columns, which the middleware does "
                "not enforce: remove them or use the mcp command"
            )
        allowed = frozenset([allow] if isinstance(allow, str) else allow)
        if not sql_tools:
            raise ProxyConfigError("name at least one tool that runs SQL in sql_tools")
        if both := sorted(allowed & set(sql_tools)):
            raise ProxyConfigError(f"in both sql_tools and allow: {', '.join(both)}")
        self._guard = guard
        self._sql_tools = dict(sql_tools)
        self._allowed = allowed
        self._context = context

    async def on_list_tools(self, context: Any, call_next: Any) -> Sequence[Any]:
        """Show only the tools that can be called."""
        tools = await call_next(context)
        names = {tool.name for tool in tools}
        if missing := sorted(set(self._sql_tools) - names):
            logger.warning("the server has no tool called %s", ", ".join(missing))
        return [t for t in tools if t.name in self._sql_tools or t.name in self._allowed]

    async def on_call_tool(self, context: Any, call_next: Any) -> Any:
        """Run the tool with the query that the guard wrote, or refuse the call."""
        name, arguments = context.message.name, context.message.arguments or {}
        if name in self._allowed:
            if carried := sql_like_names(arguments):
                raise ToolError(
                    f"tool_not_allowed: {name!r} was called with {carried[0]!r}, which can be SQL "
                    "that nobody checks"
                )
            return await call_next(context)
        argument = self._sql_tools.get(name)
        if argument is None:
            raise ToolError(f"tool_not_allowed: the tool {name!r} is not available")
        sql = arguments.get(argument)
        if not isinstance(sql, str):
            raise ToolError(f"invalid_arguments: {argument!r} must be a string of SQL")
        message = context.message.model_copy(
            update={"arguments": {**arguments, argument: self._checked(sql)}}
        )
        try:
            return await call_next(context.copy(message=message))
        except Exception as exc:  # the text of a database error can hold values of the rows
            raise ToolError(without_values(str(exc), sql)) from None

    def _checked(self, sql: str) -> str:
        try:
            values = self._context() if callable(self._context) else self._context
            result = self._guard.check(sql, values)
        except Exception as exc:  # fail closed, and the message could quote the SQL
            logger.error("the query could not be checked: %s", type(exc).__name__)
            raise ToolError("guard_error: the query could not be checked") from None
        if not result.ok or result.sql is None:
            raise ToolError(violation_text(result.violations))
        return result.sql

    async def on_list_resources(self, context: Any, call_next: Any) -> Sequence[Any]:
        return []

    async def on_list_resource_templates(self, context: Any, call_next: Any) -> Sequence[Any]:
        return []

    async def on_list_prompts(self, context: Any, call_next: Any) -> Sequence[Any]:
        return []

    async def on_read_resource(self, context: Any, call_next: Any) -> Any:
        """Refused: a resource can read the database without a query that we can check."""
        raise NotFoundError("resource_not_allowed: resources are not available")

    async def on_get_prompt(self, context: Any, call_next: Any) -> Any:
        raise NotFoundError("prompt_not_allowed: prompts are not available")


def setup_middleware(mcp: Any) -> None:
    """Add the guard to ``mcp`` with the files that the environment names.

    ``SQLGUARD_POLICY`` is the policy and ``SQLGUARD_MAP`` the map of ``sqlguardllm proxy``.
    ``SQLGUARD_CONTEXT`` has the values of the row filters, as a JSON object.

    Raises:
        ProxyConfigError: If one is missing or not valid. The server must not start without guard.
    """
    policy, tools = os.environ.get("SQLGUARD_POLICY"), os.environ.get("SQLGUARD_MAP")
    if not policy or not tools:
        raise ProxyConfigError("set SQLGUARD_POLICY and SQLGUARD_MAP to the policy and the map")
    guard, names = Guard(Policy.from_file(policy)), load_map(tools)
    _same_dialect(guard, names)
    try:
        values = json.loads(os.environ.get("SQLGUARD_CONTEXT") or "{}")
    except ValueError:
        values = None
    if not isinstance(values, dict):
        raise ProxyConfigError("SQLGUARD_CONTEXT must be a JSON object")
    mcp.add_middleware(
        SqlGuardMiddleware(guard, names.sql_tools, allow=names.passthrough, context=values)
    )


def _same_dialect(guard: Guard, names: ProxyMap) -> None:
    if names.dialect is not None and names.dialect.lower() != guard.policy.dialect.lower():
        raise ProxyConfigError(
            f"the map is for dialect {names.dialect!r} but the policy uses {guard.policy.dialect!r}"
        )
