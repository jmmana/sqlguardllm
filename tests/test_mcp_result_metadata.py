"""MCP results that say what the guard did (#295): exact truncation, status, rewrites, schemas."""

from __future__ import annotations

import itertools
import json
import os
import sqlite3
import sys
from pathlib import Path
from typing import Any, cast

import anyio
from mcp import Client, StdioServerParameters
from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, TextContent

from sqlguardllm import Guard, Policy
from sqlguardllm._cost import CostEstimate
from sqlguardllm.mcp_server import _violation_text, create_server
from sqlguardllm.proxy import Proxy, ProxyMap

SECRET = "tenant-secret-9d41"
CONTEXT: dict[str, Any] = {"user": {"branch": 1, "token": SECRET}}


_COUNTER = itertools.count()


def database(directory: Path, rows: int) -> str:
    path = directory / f"t{next(_COUNTER)}.db"
    with sqlite3.connect(path) as conn:
        conn.executescript(
            "CREATE TABLE items (id INTEGER PRIMARY KEY, branch INTEGER, name TEXT, phone TEXT);"
        )
        conn.executemany(
            "INSERT INTO items (branch, name, phone) VALUES (1, ?, '555-0100')",
            [(f"n{i}",) for i in range(rows)],
        )
        conn.execute("INSERT INTO items (branch, name, phone) VALUES (2, 'other', '555-0199')")
    conn.close()
    return f"sqlite:///{path}"


def server(tmp_path: Path, rows: int, **policy: Any) -> MCPServer[Any]:
    values: dict[str, Any] = {"dialect": "sqlite", "tables": {"items"}, "max_rows": 5}
    values.update(policy)
    return create_server(Policy(**values), database(tmp_path, rows), context=CONTEXT)


def run(srv: MCPServer[Any], sql: str) -> dict[str, Any]:
    async def go() -> CallToolResult:
        async with Client(srv) as client:
            return await client.call_tool("query", {"sql": sql})

    result = anyio.run(go)
    assert not result.is_error, result.content
    assert result.structured_content is not None
    return cast(dict[str, Any], result.structured_content)


# --- truncated is exact -------------------------------------------------------------------


def test_exactly_the_cap_is_not_truncated(tmp_path: Path) -> None:
    data = run(server(tmp_path, 5), "SELECT name FROM items WHERE branch = 1")
    assert data["row_count"] == 5 and data["truncated"] is False
    assert data["limit_reached"] is True  # the old field can't tell: it is why truncated exists


def test_one_more_than_the_cap_is_truncated(tmp_path: Path) -> None:
    data = run(server(tmp_path, 6), "SELECT name FROM items WHERE branch = 1")
    assert data["row_count"] == 5 and data["truncated"] is True
    assert [row[0] for row in data["rows"]] == ["n0", "n1", "n2", "n3", "n4"]


def test_a_limit_the_model_wrote_is_not_a_truncation(tmp_path: Path) -> None:
    data = run(server(tmp_path, 9), "SELECT name FROM items WHERE branch = 1 LIMIT 3")
    assert data["row_count"] == 3 and data["truncated"] is False
    assert data["rewrites"]["limit_added"] is False and data["applied_limit"] == 3


def test_a_limit_above_the_cap_is_cut_and_reported(tmp_path: Path) -> None:
    data = run(server(tmp_path, 9), "SELECT name FROM items WHERE branch = 1 LIMIT 50")
    assert data["row_count"] == 5 and data["truncated"] is True
    assert data["applied_limit"] == 5 and data["rewrites"]["limit_added"] is True


def test_truncation_is_exact_without_a_policy_row_cap(tmp_path: Path) -> None:
    srv = server(tmp_path, 1001, max_rows=None)
    data = run(srv, "SELECT name FROM items WHERE branch = 1")
    assert data["row_count"] == 1000 and data["truncated"] is True
    assert data["applied_limit"] is None


# --- status and rewrites ------------------------------------------------------------------


def test_a_plain_query_is_allowed(tmp_path: Path) -> None:
    data = run(server(tmp_path, 3), "SELECT name FROM items WHERE id = 1 LIMIT 5")
    assert data["status"] == "allowed" and data["warnings"] == []
    assert data["rewrites"] == {"row_filters": [], "masked_columns": {}, "limit_added": False}


def test_row_filters_and_masks_are_named_without_their_values(tmp_path: Path) -> None:
    srv = server(
        tmp_path,
        3,
        row_filters={"items": "branch = {user.branch}"},
        masked_columns={"items.phone": "redact"},
    )
    data = run(srv, "SELECT name, phone FROM items")
    assert data["status"] == "rewritten"
    assert data["rewrites"]["row_filters"] == ["items"]
    assert data["rewrites"]["masked_columns"] == {"items.phone": "redact"}
    assert data["rewrites"]["limit_added"] is True
    assert all(row[1] == "***" for row in data["rows"])
    assert SECRET not in json.dumps(data) and '"branch = ' not in json.dumps(data["rewrites"])
    assert len(data["rows"]) == 3  # the filter hid the other branch's row


def test_advice_appears_only_when_the_policy_asks(tmp_path: Path) -> None:
    assert "advice" not in run(server(tmp_path, 3), "SELECT * FROM items WHERE id = 1")
    on = run(server(tmp_path, 3, advice={"warn_below": 90}), "SELECT * FROM items")
    assert on["advice"]["score"] < 90
    assert on["status"] == "warned" and "warn_below" in on["warnings"][0]
    clean = run(
        server(tmp_path, 3, advice={"warn_below": 90}),
        "SELECT name FROM items WHERE id = 1 LIMIT 5",
    )
    assert clean["status"] == "allowed" and clean["advice"]["score"] == 100


# --- schemas ------------------------------------------------------------------------------


def test_every_tool_advertises_a_typed_output_schema(tmp_path: Path) -> None:
    srv = server(tmp_path, 3)

    async def go() -> dict[str, Any]:
        async with Client(srv) as client:
            return {t.name: t.output_schema for t in (await client.list_tools()).tools}

    schemas = anyio.run(go)
    assert set(schemas["query"]["properties"]) >= {
        "status",
        "columns",
        "rows",
        "row_count",
        "truncated",
        "applied_limit",
        "rewrites",
        "warnings",
    }
    assert "ok" in schemas["explain_query"]["properties"]
    assert "tables" in schemas["list_tables"]["properties"]
    assert "select_star_allowed" in schemas["describe_table"]["properties"]
    assert schemas["query"]["properties"]["status"]["enum"] == ["allowed", "rewritten", "warned"]


def test_responses_have_every_required_field_of_their_schemas(tmp_path: Path) -> None:
    srv = server(tmp_path, 3, advice={})

    async def go() -> list[tuple[dict[str, Any], Any]]:
        out = []
        async with Client(srv) as client:
            schemas = {t.name: t.output_schema for t in (await client.list_tools()).tools}
            calls = {
                "list_tables": {},
                "describe_table": {"table": "items"},
                "explain_query": {"sql": "SELECT name FROM items"},
                "query": {"sql": "SELECT name FROM items LIMIT 2"},
            }
            for name, args in calls.items():
                result = await client.call_tool(name, args)
                assert not result.is_error, (name, result.content)
                out.append((schemas[name] or {}, result.structured_content))
        return out

    for schema, data in anyio.run(go):
        assert set(schema["required"]) <= set(data), (schema["title"], sorted(data))
        try:
            import jsonschema  # noqa: PLC0415 - optional: stronger check when it is installed
        except ImportError:
            continue
        jsonschema.validate(data, schema)


def test_a_refusal_is_still_a_tool_error_with_the_code(tmp_path: Path) -> None:
    async def go() -> CallToolResult:
        async with Client(server(tmp_path, 3)) as client:
            return await client.call_tool("query", {"sql": "DELETE FROM items"})

    result = anyio.run(go)
    assert result.is_error
    text = "".join(b.text for b in result.content if isinstance(b, TextContent))
    assert "not_a_query" in text


# --- the proxy ----------------------------------------------------------------------------


class _Upstream:
    def __init__(self, tools: list[dict[str, Any]]) -> None:
        self.tools = tools

    def request(self, method: str, params: Any) -> dict[str, Any]:
        result: dict[str, Any] = {"tools": self.tools} if method == "tools/list" else {}
        return {"jsonrpc": "2.0", "id": 1, "result": result}

    def notify(self, method: str, params: Any = None) -> None: ...

    def close(self) -> None: ...


def listed(upstream_tools: list[dict[str, Any]], **policy: Any) -> dict[str, Any]:
    values: dict[str, Any] = {"dialect": "postgres", "tables": {"invoices"}}
    values.update(policy)
    config = ProxyMap({"execute_sql": "sql"}, frozenset({"search_objects"}), "postgres")
    proxy = Proxy(Guard(Policy(**values)), config, _Upstream(upstream_tools), None, lambda m: None)
    reply = proxy.handle({"jsonrpc": "2.0", "id": 7, "method": "tools/list"})
    assert reply is not None
    return {t["name"]: t for t in reply["result"]["tools"]}


UPSTREAM = [
    {
        "name": "execute_sql",
        "inputSchema": {"properties": {"sql": {"type": "string"}}},
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "title": "Run SQL"},
    },
    {
        "name": "search_objects",
        "inputSchema": {"properties": {"pattern": {"type": "string"}}},
        "annotations": {"readOnlyHint": False},
    },
]


def test_a_guarded_sql_tool_is_advertised_read_only() -> None:
    tools = listed(UPSTREAM)
    assert tools["execute_sql"]["annotations"] == {
        "readOnlyHint": True,
        "destructiveHint": False,
        "title": "Run SQL",
    }


def test_passthrough_tools_are_left_alone() -> None:
    assert listed(UPSTREAM)["search_objects"]["annotations"] == {"readOnlyHint": False}


def test_a_tool_with_no_annotations_gets_the_read_only_hints() -> None:
    bare = [{"name": "execute_sql", "inputSchema": {"properties": {"sql": {"type": "string"}}}}]
    assert listed(bare)["execute_sql"]["annotations"] == {
        "readOnlyHint": True,
        "destructiveHint": False,
    }


def test_no_read_only_claim_when_procedures_can_run() -> None:
    procedures: dict[str, Any] = {"refresh": {"params": {}}}
    tools = listed(UPSTREAM, procedures=procedures)
    assert tools["execute_sql"]["annotations"]["readOnlyHint"] is False


# --- what #295 asked to prove besides the fields ----------------------------------------


def test_a_query_refused_by_the_cost_guard_is_a_tool_error(tmp_path: Path) -> None:
    srv = create_server(
        Policy(dialect="sqlite", tables={"items"}, max_rows=5),
        database(tmp_path, 3),
        context=CONTEXT,
        max_cost=10.0,
        estimator=lambda _conn, _sql: CostEstimate(500.0, 10.0),
    )

    async def go() -> CallToolResult:
        async with Client(srv) as client:
            return await client.call_tool("query", {"sql": "SELECT name FROM items"})

    result = anyio.run(go)
    assert result.is_error
    message = "".join(b.text for b in result.content if isinstance(b, TextContent))
    assert "500" in message and "rows" not in (result.structured_content or {})


REFUSED = [
    "DELETE FROM items",
    "SELECT * FROM secrets",
    "SELECT phone FROM items; SELECT 1",
    "SELECT pg_sleep(1)",
]


def test_refusal_text_and_hints_are_exactly_what_the_guard_says(tmp_path: Path) -> None:
    """The result fields changed; the rejection text the model retries from did not (#217)."""
    policy = Policy(dialect="sqlite", tables={"items"}, hidden_columns={"items.phone"}, max_rows=5)
    srv = create_server(policy, database(tmp_path, 3), context=CONTEXT)
    guard = Guard(policy)
    queries = [*REFUSED, "SELECT phone FROM items"]

    async def go() -> list[str]:
        out = []
        async with Client(srv) as client:
            for sql in queries:
                result = await client.call_tool("query", {"sql": sql})
                assert result.is_error, sql
                out.append("".join(b.text for b in result.content if isinstance(b, TextContent)))
        return out

    for sql, message in zip(queries, anyio.run(go), strict=True):
        expected = _violation_text(guard.check(sql, CONTEXT).violations, include_fix=True)
        assert message == f"Error executing tool query: {expected}", sql


def test_the_real_stdio_server_returns_the_new_fields(tmp_path: Path) -> None:
    """The real command over stdio, started the way Claude Desktop, Cursor and VS Code do."""
    url = database(tmp_path, 7)
    policy = tmp_path / "policy.json"
    policy.write_text(
        json.dumps({"dialect": "sqlite", "tables": ["items"], "max_rows": 5, "advice": {}})
    )
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "sqlguardllm", "mcp", "--policy", str(policy)],
        env={**os.environ, "DATABASE_URL": url},
    )

    async def go() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        with anyio.fail_after(60):
            async with Client(params) as client:
                listed = {t.name: t.output_schema for t in (await client.list_tools()).tools}
                cut = await client.call_tool("query", {"sql": "SELECT name FROM items"})
                fine = await client.call_tool("query", {"sql": "SELECT name FROM items LIMIT 2"})
                assert cut.structured_content is not None and fine.structured_content is not None
                return listed, cut.structured_content, fine.structured_content

    schemas, cut, fine = anyio.run(go)
    assert all(schema and schema["type"] == "object" for schema in schemas.values())
    assert cut["truncated"] is True and cut["row_count"] == 5 and cut["status"] == "rewritten"
    assert cut["rewrites"]["limit_added"] is True and cut["advice"]["score"] < 100
    assert fine["truncated"] is False and fine["applied_limit"] == 2 and fine["row_count"] == 2
