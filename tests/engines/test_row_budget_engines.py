"""Verify per-source MCP row accounting against PostgreSQL."""

from __future__ import annotations

import os
from uuid import uuid4

import anyio
import pytest
from mcp import Client
from mcp.types import TextContent

from sqlguardllm import Policy
from sqlguardllm.mcp_server import create_server
from sqlguardllm.session_limits import RowBudgets

sa = pytest.importorskip("sqlalchemy")


def test_postgres_mcp_row_budget_is_scoped_to_the_session() -> None:
    url = os.environ.get("SQLGUARD_PG_URL")
    if not url:
        if os.environ.get("SQLGUARD_REQUIRE_ENGINES") == "1":
            pytest.fail("PostgreSQL: SQLGUARD_PG_URL not set")
        pytest.skip("PostgreSQL: SQLGUARD_PG_URL not set")

    table = f"sg_budget_{uuid4().hex}"
    engine = sa.create_engine(url)
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql(
                f"CREATE TABLE public.{table} (id INTEGER PRIMARY KEY, label TEXT)"
            )
            conn.exec_driver_sql(f"INSERT INTO public.{table} VALUES (1, 'a'), (2, 'b'), (3, 'c')")

        session = "first"
        server = create_server(
            Policy(dialect="postgres", tables={f"public.{table}"}),
            engine,
            row_budgets=RowBudgets(
                {table: 3},
                window_seconds=60,
                reject_offset=True,
                keyset_columns={table: "id"},
                keyset_page_limit=1,
            ),
            session_id=lambda: session,
        )

        async def verify() -> None:
            nonlocal session
            query = {"sql": f"SELECT id FROM public.{table} WHERE id <= 2 ORDER BY 1"}
            with anyio.fail_after(30):
                async with Client(server) as client:
                    page = await client.call_tool("query", {"sql": query["sql"] + " OFFSET 1"})
                    cursor = await client.call_tool("query", {"sql": query["sql"] + " LIMIT 1"})
                    composite = {
                        "sql": f"SELECT id FROM public.{table} WHERE (id, label) > (1, 'a') "
                        "ORDER BY id, label LIMIT 1"
                    }
                    repeated = await client.call_tool("query", composite)
                    allowed = await client.call_tool("query", query)
                    blocked = await client.call_tool("query", query)
                    session = "second"
                    clean = await client.call_tool("query", query)
            assert page.is_error
            assert cursor.structured_content is not None
            assert cursor.structured_content["rows"] == [[1]]
            assert repeated.is_error
            assert any(
                "paging_detected: Keyset pagination" in item.text
                for item in repeated.content
                if isinstance(item, TextContent)
            )
            assert any(
                "paging_detected" in item.text
                for item in page.content
                if isinstance(item, TextContent)
            )
            assert allowed.structured_content is not None
            assert allowed.structured_content["rows"] == [[1], [2]]
            assert blocked.is_error and blocked.structured_content is None
            assert any(
                "row_budget_exceeded" in item.text
                for item in blocked.content
                if isinstance(item, TextContent)
            )
            assert clean.structured_content == allowed.structured_content

        anyio.run(verify)

        fixed_server = create_server(
            Policy(
                dialect="postgres",
                tables={f"public.{table}"},
                aggregate_only={f"public.{table}": 2},
            ),
            engine,
            row_budgets=RowBudgets({table: 2}, 60, fixed_aggregate_sources=[table]),
            single_session=True,
        )

        async def verify_fixed_aggregate() -> None:
            sql = f"SELECT SUM(id) FROM public.{table}"
            with anyio.fail_after(30):
                async with Client(fixed_server) as client:
                    full = await client.call_tool("query", {"sql": sql})
                    narrowed = await client.call_tool("query", {"sql": sql + " WHERE id <= 2"})
                    count = await client.call_tool(
                        "query", {"sql": f"SELECT COUNT(*) FROM public.{table}"}
                    )
            assert count.structured_content is not None
            assert count.structured_content["rows"] == [[3]]
            assert full.structured_content is not None
            assert full.structured_content["rows"] == [[6]]
            assert narrowed.is_error and narrowed.structured_content is None
            assert any(
                "aggregate_shape_restricted" in item.text
                for item in narrowed.content
                if isinstance(item, TextContent)
            )

        anyio.run(verify_fixed_aggregate)
        with engine.begin() as conn:
            conn.exec_driver_sql(
                f"INSERT INTO public.{table} SELECT id, 'x' FROM generate_series(4, 8) AS id"
            )
        filtered_server = create_server(
            Policy(
                dialect="postgres",
                tables={f"public.{table}"},
                aggregate_only={f"public.{table}": 2},
            ),
            engine,
            row_budgets=RowBudgets(
                {table: 8},
                60,
                fixed_aggregate_sources=[table],
                cohorts={table: ("id", 2)},
                cohort_id_filter_sources=[table],
            ),
            single_session=True,
        )

        async def verify_filtered_cohort() -> None:
            sql = f"SELECT COUNT(*) FROM public.{table}"
            with anyio.fail_after(30):
                async with Client(filtered_server) as client:
                    total = await client.call_tool("query", {"sql": sql})
                    near = await client.call_tool("query", {"sql": sql + " WHERE id <= 7"})
                    separate = await client.call_tool("query", {"sql": sql + " WHERE id <= 5"})
            assert total.structured_content is not None
            assert total.structured_content["rows"] == [[8]]
            assert near.is_error and near.structured_content is None
            assert any(
                "differencing:" in item.text
                for item in near.content
                if isinstance(item, TextContent)
            ), near.content
            assert separate.structured_content is not None
            assert separate.structured_content["rows"] == [[5]]

        anyio.run(verify_filtered_cohort)
    finally:
        with engine.begin() as conn:
            conn.exec_driver_sql(f"DROP TABLE IF EXISTS public.{table}")
        engine.dispose()
