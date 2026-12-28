"""``sqlguardllm protect`` end to end on PostgreSQL with dbhub (#216).

Writes a fictional Cursor config for dbhub, runs ``protect --apply``, starts the rewritten entry
and talks to it with a real MCP client. It starts dbhub with ``npx``, so it only runs when
SQLGUARD_PROXY_UPSTREAMS=1 and SQLGUARD_PG_URL are set (the ``proxy-upstreams`` CI job).
"""

from __future__ import annotations

import io
import json
import os
import sys
from pathlib import Path
from typing import Any

import anyio
import pytest
from mcp import Client, StdioServerParameters
from mcp.types import CallToolResult, TextContent

from sqlguardllm.cli import main

sa = pytest.importorskip("sqlalchemy")
TABLE = "sg_prot_customers"


def text(result: CallToolResult) -> str:
    return "".join(b.text for b in result.content if isinstance(b, TextContent))


@pytest.mark.skipif(
    os.environ.get("SQLGUARD_PROXY_UPSTREAMS") != "1" or not os.environ.get("SQLGUARD_PG_URL"),
    reason="starts dbhub with npx; set SQLGUARD_PROXY_UPSTREAMS=1 and SQLGUARD_PG_URL",
)
def test_protect_wraps_dbhub_on_postgres(tmp_path: Path) -> None:
    url = os.environ["SQLGUARD_PG_URL"]
    engine = sa.create_engine(url)
    with engine.begin() as conn:
        conn.execute(sa.text(f"DROP TABLE IF EXISTS {TABLE}"))
        conn.execute(
            sa.text(f"CREATE TABLE {TABLE} (id INT, city TEXT, email TEXT, password_hash TEXT)")
        )
        conn.execute(sa.text(f"INSERT INTO {TABLE} VALUES (1, 'Lima', 'a@example.test', 'x1')"))
    engine.dispose()

    dsn = url.replace("postgresql+psycopg", "postgresql")
    home = tmp_path / "home"
    config = home / ".cursor" / "mcp.json"
    config.parent.mkdir(parents=True)
    entry = {
        "command": "npx",
        "args": ["-y", "@bytebase/dbhub@2.9.0", "--transport", "stdio", "--dsn", dsn],
    }
    config.write_text(json.dumps({"mcpServers": {"pg": entry}}), encoding="utf-8")

    out, err = io.StringIO(), io.StringIO()
    code = main(
        ["protect", "--apply", "--home", str(home), "--project", str(tmp_path)],
        stdout=out,
        stderr=err,
    )
    assert code == 0, out.getvalue()
    password = dsn.split("@")[0].split(":")[-1]
    assert password not in out.getvalue() + err.getvalue()
    assert f"hidden  {TABLE}.password_hash" in out.getvalue()

    new = json.loads(config.read_text())["mcpServers"]["pg"]
    assert new["command"] == "sqlguardllm" and new["args"][0] == "proxy"
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "sqlguardllm", *new["args"]], env=dict(os.environ)
    )

    async def go() -> dict[str, Any]:
        found: dict[str, Any] = {}
        with anyio.fail_after(240):
            async with Client(params) as client:
                found["tools"] = [t.name for t in (await client.list_tools()).tools]
                for key, sql in {
                    "ok": f"SELECT id, city FROM {TABLE}",
                    "masked": f"SELECT email FROM {TABLE}",
                    "hidden": f"SELECT password_hash FROM {TABLE}",
                    "delete": f"DELETE FROM {TABLE}",
                }.items():
                    found[key] = await client.call_tool("execute_sql", {"sql": sql})
        return found

    result = anyio.run(go)
    assert result["tools"] == ["execute_sql"], result["tools"]
    assert not result["ok"].is_error and "Lima" in text(result["ok"]), text(result["ok"])
    assert not result["masked"].is_error and "example.test" not in text(result["masked"])
    assert result["hidden"].is_error and "hidden_column" in text(result["hidden"])
    assert result["delete"].is_error and "not_a_query" in text(result["delete"])
