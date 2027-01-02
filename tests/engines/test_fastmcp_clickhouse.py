"""The middleware inside the real mcp-clickhouse, on a real ClickHouse, with no code of ours.

It only runs when SQLGUARD_CLICKHOUSE_HOST is set (the ``proxy-upstreams`` CI job).
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("mcp_clickhouse")
clickhouse_connect = pytest.importorskip("clickhouse_connect")

from fastmcp import Client  # noqa: E402
from fastmcp.client.transports import StdioTransport  # noqa: E402

HOST = os.environ.get("SQLGUARD_CLICKHOUSE_HOST", "")
PASSWORD = os.environ.get("SQLGUARD_CLICKHOUSE_PASSWORD", "")
pytestmark = pytest.mark.skipif(not HOST, reason="set SQLGUARD_CLICKHOUSE_HOST")

QUERIES = {
    "total": "SELECT sum(total) AS total FROM sales",
    "hidden": "SELECT email FROM sales",
    "system": "SELECT name FROM system.users",
    "drop": "DROP TABLE sales",
    "error": "SELECT toInt32(name) AS n FROM sales",
}


def _ask(env: dict[str, str]) -> tuple[list[str], dict[str, str]]:
    """The tools that the server shows, and the answer to each query."""

    async def run() -> tuple[list[str], dict[str, str]]:
        code = "from mcp_clickhouse.main import main; main()"
        async with Client(StdioTransport(sys.executable, ["-c", code], env=env)) as client:
            answers = {}
            for name, sql in QUERIES.items():
                result: Any = await client.call_tool(
                    "run_query", {"query": sql}, raise_on_error=False
                )
                answers[name] = " ".join(getattr(part, "text", "") for part in result.content)
            return [tool.name for tool in await client.list_tools()], answers

    return asyncio.run(run())


def test_mcp_clickhouse_with_the_guard(tmp_path: Path) -> None:
    database = clickhouse_connect.get_client(host=HOST, username="default", password=PASSWORD)
    database.command("DROP TABLE IF EXISTS sales")
    database.command(
        "CREATE TABLE sales (company Int32, total Int32, name String, email String) "
        "ENGINE = MergeTree ORDER BY company"
    )
    database.command("INSERT INTO sales VALUES (1, 10, 'Ann', 'a@x.test'), (2, 500, 'Bob', 'b')")
    policy, names = tmp_path / "policy.json", tmp_path / "map.json"
    policy.write_text(
        json.dumps(
            {
                "dialect": "clickhouse",
                "tables": ["sales"],
                "hidden_columns": ["sales.email"],
                "row_filters": {"sales": "company IN ({company})"},
            }
        )
    )
    names.write_text(json.dumps({"sql_tools": {"run_query": {"sql_arg": "query"}}}))
    env = {
        "PATH": os.environ.get("PATH", ""),
        "CLICKHOUSE_HOST": HOST,
        "CLICKHOUSE_PORT": "8123",
        "CLICKHOUSE_USER": "default",
        "CLICKHOUSE_PASSWORD": PASSWORD,
        "CLICKHOUSE_SECURE": "false",
    }
    tools, answers = _ask(env)
    assert len(tools) > 1 and "510" in answers["total"] and "a@x.test" in answers["hidden"]

    tools, answers = _ask(
        {
            **env,
            "MCP_MIDDLEWARE_MODULE": "sqlguardllm.fastmcp",
            "SQLGUARD_POLICY": str(policy),
            "SQLGUARD_MAP": str(names),
            "SQLGUARD_CONTEXT": '{"company": 1}',
        }
    )
    assert tools == ["run_query"]
    assert "10" in answers["total"] and "510" not in answers["total"]
    assert "hidden_column" in answers["hidden"]
    assert "table_not_allowed" in answers["system"]
    assert "not_a_query" in answers["drop"]
    assert answers["error"] and "Ann" not in answers["error"] and "Bob" not in answers["error"]
    assert database.command("SELECT count() FROM sales") == 2
