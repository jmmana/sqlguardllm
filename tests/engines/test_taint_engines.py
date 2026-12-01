"""Verify MCP session taint against a live PostgreSQL database."""

from __future__ import annotations

import os
from uuid import uuid4

import anyio
import pytest
from mcp import Client
from mcp.types import TextContent

from sqlguardllm import Policy
from sqlguardllm.mcp_server import create_server

sa = pytest.importorskip("sqlalchemy")


def test_postgres_taint_is_scoped_to_the_session() -> None:
    url = os.environ.get("SQLGUARD_PG_URL")
    if not url:
        if os.environ.get("SQLGUARD_REQUIRE_ENGINES") == "1":
            pytest.fail("PostgreSQL: SQLGUARD_PG_URL not set")
        pytest.skip("PostgreSQL: SQLGUARD_PG_URL not set")

    suffix = uuid4().hex
    tickets = f"sg_taint_tickets_{suffix}"
    records = f"sg_taint_records_{suffix}"
    engine = sa.create_engine(url)
    session = "first"
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql(f"CREATE TABLE {tickets} (body TEXT)")
            conn.exec_driver_sql(f"CREATE TABLE {records} (value TEXT)")
            conn.exec_driver_sql(f"INSERT INTO {tickets} VALUES ('sample ticket')")
            conn.exec_driver_sql(f"INSERT INTO {records} VALUES ('synthetic record')")

        policy = Policy(
            dialect="postgres",
            tables={tickets, records},
            untrusted_columns={f"{tickets}.body"},
            sensitive_tables={records},
        )
        server = create_server(policy, url, session_id=lambda: session)

        async def verify() -> None:
            nonlocal session
            with anyio.fail_after(30):
                async with Client(server) as client:
                    read = await client.call_tool("query", {"sql": f"SELECT body FROM {tickets}"})
                    assert not read.is_error
                    sql = {"sql": f"SELECT value FROM {records}"}
                    blocked = await client.call_tool("query", sql)
                    assert blocked.is_error
                    assert any(
                        "tainted_session" in item.text
                        for item in blocked.content
                        if isinstance(item, TextContent)
                    )
                    session = "second"
                    allowed = await client.call_tool("query", sql)
                    assert not allowed.is_error
                    assert any(
                        "synthetic record" in item.text
                        for item in allowed.content
                        if isinstance(item, TextContent)
                    )

        anyio.run(verify)
    finally:
        with engine.begin() as conn:
            conn.exec_driver_sql(f"DROP TABLE IF EXISTS {records}")
            conn.exec_driver_sql(f"DROP TABLE IF EXISTS {tickets}")
        engine.dispose()
