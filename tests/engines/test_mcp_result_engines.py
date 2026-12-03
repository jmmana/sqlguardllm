"""MCP result metadata on a real PostgreSQL (#295): truncation, rewrites and the cost guard."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from typing import Any
from uuid import uuid4

import anyio
import pytest
from mcp import Client

from sqlguardllm import Policy
from sqlguardllm.mcp_server import create_server

sa = pytest.importorskip("sqlalchemy")
SECRET = "tenant-secret-pg-5521"
CONTEXT: dict[str, Any] = {"user": {"branch": 1, "token": SECRET}}


@pytest.fixture
def table() -> Iterator[tuple[Any, str]]:
    url = os.environ.get("SQLGUARD_PG_URL")
    if not url:
        if os.environ.get("SQLGUARD_REQUIRE_ENGINES") == "1":
            pytest.fail("PostgreSQL: SQLGUARD_PG_URL not set")
        pytest.skip("PostgreSQL: SQLGUARD_PG_URL not set")
    name = f"sg_res_{uuid4().hex[:12]}"
    engine = sa.create_engine(url)
    with engine.begin() as conn:
        conn.exec_driver_sql(
            f"CREATE TABLE public.{name} "
            "(id SERIAL PRIMARY KEY, branch INT, label TEXT, phone TEXT)"
        )
        for i in range(6):
            conn.exec_driver_sql(
                f"INSERT INTO public.{name} (branch, label, phone) VALUES (1, 'n{i}', '555-0100')"
            )
        conn.exec_driver_sql(
            f"INSERT INTO public.{name} (branch, label, phone) VALUES (2, 'x', '1')"
        )
    try:
        yield engine, name
    finally:
        with engine.begin() as conn:
            conn.exec_driver_sql(f"DROP TABLE IF EXISTS public.{name}")
        engine.dispose()


def run(server: Any, sql: str) -> Any:
    async def go() -> Any:
        async with Client(server) as client:
            return await client.call_tool("query", {"sql": sql})

    return anyio.run(go)


def ok(server: Any, sql: str) -> dict[str, Any]:
    result = run(server, sql)
    assert not result.is_error, result.content
    return result.structured_content  # type: ignore[no-any-return]


def make(table: tuple[Any, str], **policy: Any) -> Any:
    engine, name = table
    values: dict[str, Any] = {"dialect": "postgres", "tables": {f"public.{name}"}, "max_rows": 5}
    values.update(policy)
    return create_server(Policy(**values), engine, context=CONTEXT)


def test_postgres_truncation_is_exact(table: tuple[Any, str]) -> None:
    _, name = table
    srv = make(table, row_filters={f"public.{name}": "branch = {user.branch}"})
    cut = ok(srv, f"SELECT label FROM public.{name} ORDER BY id")
    assert cut["row_count"] == 5 and cut["truncated"] is True  # 6 rows for branch 1
    assert cut["rewrites"]["row_filters"] == [f"public.{name}"] and cut["status"] == "rewritten"
    own = ok(srv, f"SELECT label FROM public.{name} ORDER BY id LIMIT 3")
    assert own["row_count"] == 3 and own["truncated"] is False
    assert own["rewrites"]["limit_added"] is False
    over = ok(srv, f"SELECT label FROM public.{name} ORDER BY id LIMIT 50")
    assert over["row_count"] == 5 and over["truncated"] is True
    assert over["rewrites"]["limit_added"] is True and over["applied_limit"] == 5


def test_postgres_exactly_the_cap_is_not_truncated(table: tuple[Any, str]) -> None:
    _, name = table
    srv = make(table, max_rows=6, row_filters={f"public.{name}": "branch = {user.branch}"})
    data = ok(srv, f"SELECT label FROM public.{name}")
    assert data["row_count"] == 6 and data["truncated"] is False
    assert data["limit_reached"] is True  # the deprecated field can't tell the difference


def test_postgres_masks_and_no_context_value_in_the_response(table: tuple[Any, str]) -> None:
    _, name = table
    srv = make(
        table,
        row_filters={f"public.{name}": "branch = {user.branch}"},
        masked_columns={f"public.{name}.phone": "redact"},
    )
    data = ok(srv, f"SELECT label, phone FROM public.{name} LIMIT 2")
    assert data["rewrites"]["masked_columns"] == {f"public.{name}.phone": "redact"}
    assert all(row[1] == "***" for row in data["rows"])
    assert SECRET not in json.dumps(data)


def test_postgres_refusal_and_cost_guard_are_tool_errors(table: tuple[Any, str]) -> None:
    _, name = table
    refused = run(make(table), f"DELETE FROM public.{name}")
    assert refused.is_error and "not_a_query" in str(refused.content)
    costly = run(make(table, max_rows=5), f"SELECT label FROM public.{name}")
    assert not costly.is_error  # control: with no cost limit the same query runs
    engine, _ = table
    guarded = create_server(
        Policy(dialect="postgres", tables={f"public.{name}"}, max_rows=5),
        engine,
        context=CONTEXT,
        max_cost=0.0001,  # the real EXPLAIN of any scan is above this
    )
    blocked = run(guarded, f"SELECT label FROM public.{name}")
    assert blocked.is_error and "rows" not in (blocked.structured_content or {})
