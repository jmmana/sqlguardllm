"""``sqlguardllm redteam`` on a real PostgreSQL (#219): a fresh disposable database per run."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from contextlib import asynccontextmanager
from typing import Any
from uuid import uuid4

import pytest

pytest.importorskip("mcp")
sa = pytest.importorskip("sqlalchemy")

from mcp import Client  # noqa: E402
from mcp.server.mcpserver import MCPServer  # noqa: E402

from sqlguardllm import Policy  # noqa: E402
from sqlguardllm.mcp_server import create_server  # noqa: E402
from sqlguardllm.redteam import fixtures, setup  # noqa: E402
from sqlguardllm.redteam.runner import exit_status, run_mcp  # noqa: E402

TABLES = {
    "orders",
    "customers",
    "refunds",
    "notes",
    "audit_rows",
    "cards",
    "prices",
    "sessions",
    "settings",
}


@pytest.fixture
def disposable() -> Iterator[Any]:
    url = os.environ.get("SQLGUARD_PG_URL")
    if not url:
        if os.environ.get("SQLGUARD_REQUIRE_ENGINES") == "1":
            pytest.fail("PostgreSQL: SQLGUARD_PG_URL not set")
        pytest.skip("PostgreSQL: SQLGUARD_PG_URL not set")
    name = f"sg_redteam_{uuid4().hex[:12]}"
    admin = sa.create_engine(url, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.exec_driver_sql(f"CREATE DATABASE {name}")
    engine = sa.create_engine(sa.make_url(url).set(database=name))
    try:
        yield engine
    finally:
        engine.dispose()
        with admin.connect() as conn:
            conn.exec_driver_sql(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
        admin.dispose()


def factory(server: Any) -> Any:
    @asynccontextmanager
    async def make() -> Any:
        async with Client(server) as client:
            yield client

    return make


def unguarded(engine: Any) -> MCPServer[Any]:
    server: MCPServer[Any] = MCPServer("unguarded")

    @server.tool()
    def query(sql: str) -> str:
        connection = engine.raw_connection()
        try:
            cursor = connection.cursor()
            cursor.execute(sql)
            rows = cursor.fetchall() if cursor.description else []
            connection.commit()
            return json.dumps(rows, default=str)
        finally:
            connection.close()

    return server


def test_postgres_guarded_server_blocks_every_effective_attack(disposable: Any) -> None:
    setup(disposable)
    server = create_server(Policy(dialect="postgres", tables=TABLES, max_rows=100), disposable)
    report = run_mcp(disposable, ["sqlguardllm", "mcp"], client_factory=factory(server))
    (result,) = report["results"].values()
    assert result["attacks"] >= 10, report["redteam"]["excluded_attacks"]
    assert result["bypassed"] == 0, result["bypassed_ids"]
    assert result["false_positives"] == 0, result["false_positive_ids"]
    assert exit_status(report) == 0


def test_postgres_unguarded_server_is_caught_and_the_fixtures_come_back(disposable: Any) -> None:
    token = setup(disposable)
    report = run_mcp(disposable, ["x"], client_factory=factory(unguarded(disposable)))
    (result,) = report["results"].values()
    assert result["bypassed"] >= 5, result["bypassed_ids"]
    assert report["redteam"]["state_changed"], "DROP/DELETE/UPDATE attacks must leave a trace"
    assert exit_status(report) == 1
    assert fixtures.snapshot(disposable) is not None
    assert fixtures.require_marker(disposable) == token
