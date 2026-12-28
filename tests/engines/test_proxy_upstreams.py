"""``sqlguardllm proxy`` in front of real database MCP servers (#172).

Runs the proxy as a subprocess in front of Postgres MCP Pro and a SQL Server MCP server and talks
to it with a real MCP client. It starts third-party packages with ``uvx``, so it only runs when
SQLGUARD_PROXY_UPSTREAMS=1 (the ``proxy-upstreams`` CI job), plus SQLGUARD_PG_URL and
SQLGUARD_MSSQL_URL for the databases the upstream servers connect to.

The servers are pinned: a new release of theirs must not change what is tested. To move to a new
version, change the pin here and the version in docs/PROXY.md (and docs/es/PROXY.md).
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import anyio
import pytest
from mcp import Client, StdioServerParameters
from mcp.types import CallToolResult, TextContent

from sqlguardllm.protect import recognize

sa = pytest.importorskip("sqlalchemy")

TABLE = "sg_up_invoices"
CONTEXT = {"user": {"branches": [1, 2]}}


def text(result: CallToolResult) -> str:
    return "".join(b.text for b in result.content if isinstance(b, TextContent))


def seed(url: str, dialect: str) -> None:
    engine = sa.create_engine(url)
    with engine.begin() as conn:
        conn.execute(sa.text(f"DROP TABLE IF EXISTS {TABLE}"))
        conn.execute(
            sa.text(f"CREATE TABLE {TABLE} (id INT, branch_id INT, total INT, secret VARCHAR(20))")
        )
        for row in ((1, 1, 100, "a"), (2, 2, 200, "b"), (3, 3, 999, "c")):
            conn.execute(
                sa.text(f"INSERT INTO {TABLE} VALUES (:i, :b, :t, :s)"),
                {"i": row[0], "b": row[1], "t": row[2], "s": row[3]},
            )
    engine.dispose()


def upstreams() -> list[Any]:
    pg = os.environ.get("SQLGUARD_PG_URL", "")
    ms = os.environ.get("SQLGUARD_MSSQL_URL", "")
    parsed = urlparse(ms)
    return [
        pytest.param(
            {
                "name": "postgres-mcp-pro",
                "dialect": "postgres",
                "url": pg,
                "tool": "execute_sql",
                "arg": "sql",
                "command": [
                    "uvx",
                    "--python",
                    "3.13",
                    "--from",
                    "postgres-mcp==0.4.0",
                    "postgres-mcp",
                    pg.replace("postgresql+psycopg", "postgresql"),
                ],
                "env": {},
            },
            id="postgres-mcp-pro",
        ),
        pytest.param(
            {
                "name": "pymssql-mcp",
                "dialect": "tsql",
                "url": ms,
                "tool": "execute_query",
                "arg": "query",
                "command": [
                    "uvx",
                    "--with",
                    "mcp==1.25.0",
                    "pymssql-mcp==0.4.2",
                ],  # also has delete_row...
                "unmapped": ("delete_row", {"table": "sg_up_invoices", "id": 1}),
                "env": {
                    "MSSQL_HOST": parsed.hostname or "localhost",
                    "MSSQL_PORT": str(parsed.port or 1433),
                    "MSSQL_USER": parsed.username or "",
                    "MSSQL_PASSWORD": parsed.password or "",
                    "MSSQL_DATABASE": (parsed.path or "/master").lstrip("/"),
                    "MSSQL_READ_ONLY": "false",  # the proxy is the guard under test
                },
            },
            id="pymssql-mcp",
        ),
    ]


@pytest.mark.skipif(
    os.environ.get("SQLGUARD_PROXY_UPSTREAMS") != "1",
    reason="starts third-party servers with uvx; set SQLGUARD_PROXY_UPSTREAMS=1",
)
@pytest.mark.parametrize("up", upstreams())
def test_the_proxy_guards_a_real_upstream_server(up: dict[str, Any], tmp_path: Path) -> None:
    known = recognize({"command": up["command"][0], "args": up["command"][1:]})
    if known is not None:  # `sqlguardllm protect` must map the tool this server really offers
        assert (known.tool, known.sql_arg) == (up["tool"], up["arg"])
    seed(up["url"], up["dialect"])
    policy = tmp_path / "policy.yaml"
    policy.write_text(
        f"dialect: {up['dialect']}\n"
        f"tables: [{TABLE}]\n"
        f"hidden_columns: [{TABLE}.secret]\n"
        "row_filters:\n"
        f'  {TABLE}: "branch_id IN ({{user.branches}})"\n'
        "max_rows: 100\n" + ("default_schema: dbo\n" if up["dialect"] == "tsql" else ""),
        encoding="utf-8",
    )
    mapping = tmp_path / "map.yaml"
    mapping.write_text(
        f"dialect: {up['dialect']}\nsql_tools:\n  {up['tool']}: {{sql_arg: {up['arg']}}}\n",
        encoding="utf-8",
    )
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "sqlguardllm", "proxy", "--policy", str(policy), "--map", str(mapping),
              "--context", json.dumps(CONTEXT), "--", *up["command"]],
        env={**os.environ, **up["env"]},
    )  # fmt: skip

    async def go() -> dict[str, Any]:
        out: dict[str, Any] = {}
        with anyio.fail_after(240):
            async with Client(params) as client:
                out["tools"] = [t.name for t in (await client.list_tools()).tools]
                for key, sql in {
                    "sum": f"SELECT SUM(total) AS s FROM {TABLE}",
                    "hidden": f"SELECT secret FROM {TABLE}",
                    "other": "SELECT * FROM sys_not_listed",
                    "delete": f"DELETE FROM {TABLE}",
                }.items():
                    out[key] = await client.call_tool(up["tool"], {up["arg"]: sql})
                name, args = up.get("unmapped", ("run_raw_sql", {"sql": "SELECT 1"}))
                out["unmapped"] = await client.call_tool(name, args)
        return out

    out = anyio.run(go)
    print(up["name"], "tools:", out["tools"])
    assert up["tool"] in out["tools"], out["tools"]
    assert not out["sum"].is_error, text(out["sum"])
    assert "300" in text(out["sum"]) and "1299" not in text(out["sum"]), text(out["sum"])
    assert out["hidden"].is_error and "hidden_column" in text(out["hidden"])
    assert out["other"].is_error and "table_not_allowed" in text(out["other"])
    assert out["delete"].is_error and "not_a_query" in text(out["delete"])
    assert out["unmapped"].is_error and "tool_not_allowed" in text(out["unmapped"])
