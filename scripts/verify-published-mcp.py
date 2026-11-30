"""Exercise the installed PyPI package over stdio with the synthetic SQLite demo."""

import asyncio
import json
import os
import shutil
import sqlite3
import sys
import tempfile
from contextlib import closing
from importlib.metadata import version
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

FIXTURE = Path(__file__).resolve().parents[1] / "examples" / "mcp"


async def smoke(expected_version: str) -> None:
    assert version("sqlguardllm") == expected_version
    command = shutil.which("sqlguardllm")
    assert command, "SQLGuardLLM command missing from the isolated environment"
    with tempfile.TemporaryDirectory() as work:
        database = Path(work, "demo.db")
        with closing(sqlite3.connect(database)) as connection:
            connection.executescript((FIXTURE / "demo.sql").read_text(encoding="utf-8"))

        server = StdioServerParameters(
            command=command,
            args=[
                "mcp",
                "--policy",
                str(FIXTURE / "roles.yaml"),
                "--role",
                "manager",
                "--context",
                "@" + str(FIXTURE / "context.json"),
            ],
            env={**os.environ, "DATABASE_URL": f"sqlite:///{database.as_uri()}?mode=ro&uri=true"},
        )
        async with (
            stdio_client(server) as (reader, writer),
            ClientSession(reader, writer) as client,
        ):
            initialized = await client.initialize()
            tools = {tool.name for tool in (await client.list_tools()).tools}
            assert tools == {"list_tables", "describe_table", "explain_query", "query"}, tools
            cases = (
                ("SELECT COUNT(*) AS n FROM invoices", None),
                ("SELECT email FROM customers", "hidden_column"),
                ("DELETE FROM invoices", "not_a_query"),
            )
            for sql, expected_error in cases:
                received = await client.call_tool("query", {"sql": sql})
                result = received.model_dump(by_alias=True)
                assert result["isError"] == (expected_error is not None), result
                payload = result["content"][0]["text"]
                if expected_error:
                    assert expected_error in payload, payload
                else:
                    assert json.loads(payload)["rows"] == [[3]], payload

    protocol = initialized.model_dump(by_alias=True)["protocolVersion"]
    print(f"{expected_version}: MCP {protocol}, four tools, scoped read and two denials passed")


if __name__ == "__main__":
    asyncio.run(asyncio.wait_for(smoke(sys.argv[1]), timeout=60))
