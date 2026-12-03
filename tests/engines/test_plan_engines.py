"""PlanGuard on real PostgreSQL, MySQL and SQL Server (#292): the engine's own plans."""

from __future__ import annotations

import os
from collections.abc import Iterator
from typing import Any
from uuid import uuid4

import anyio
import pytest

from sqlguardllm import Guard, Policy
from sqlguardllm.plan import PlanGuard, sqlalchemy_runner

sa = pytest.importorskip("sqlalchemy")

ENGINES = {
    "postgresql": ("SQLGUARD_PG_URL", "postgres"),
    "mysql": ("SQLGUARD_MYSQL_URL", "mysql"),
    "mssql": ("SQLGUARD_MSSQL_URL", "tsql"),
}
ROWS = 3000


def url_for(backend: str) -> str:
    variable = ENGINES[backend][0]
    url = os.environ.get(variable)
    if not url:
        if os.environ.get("SQLGUARD_REQUIRE_ENGINES") == "1":
            pytest.fail(f"{backend}: {variable} not set")
        pytest.skip(f"{backend}: {variable} not set")
    return url


@pytest.fixture(params=list(ENGINES))
def table(request: pytest.FixtureRequest) -> Iterator[tuple[Any, str, str]]:
    backend: str = request.param
    engine = sa.create_engine(url_for(backend))
    name = f"sg_plan_{uuid4().hex[:10]}"
    with engine.begin() as conn:
        conn.exec_driver_sql(f"CREATE TABLE {name} (id INT PRIMARY KEY, name VARCHAR(40), grp INT)")
        conn.exec_driver_sql(f"CREATE INDEX {name}_grp ON {name} (grp)")
        for start in range(0, ROWS, 500):
            values = ", ".join(f"({i}, 'n{i}', {i % 50})" for i in range(start, start + 500))
            conn.exec_driver_sql(f"INSERT INTO {name} (id, name, grp) VALUES {values}")
    with engine.begin() as conn:  # statistics, so the planner knows the table is not tiny
        analyze = {
            "postgresql": f"ANALYZE {name}",
            "mysql": f"ANALYZE TABLE {name}",
            "mssql": f"UPDATE STATISTICS {name}",
        }[backend]
        conn.exec_driver_sql(analyze)
    try:
        yield engine, backend, name
    finally:
        with engine.begin() as conn:
            conn.exec_driver_sql(f"DROP TABLE IF EXISTS {name}")
        engine.dispose()


def judge(table: tuple[Any, str, str], plans: PlanGuard, sql: str) -> Any:
    engine, backend, name = table
    policy = Policy(dialect=ENGINES[backend][1], tables={name}, max_rows=ROWS)
    decision = Guard(policy).check(sql)
    assert decision.ok, decision.violations
    with engine.connect() as conn:
        verdict = plans.check(decision, sqlalchemy_runner(conn))
        conn.rollback()
    return verdict


def test_a_full_scan_is_refused_and_a_primary_key_lookup_is_not(
    table: tuple[Any, str, str],
) -> None:
    _, backend, name = table
    plans = PlanGuard(backend, full_scan_tables={name})
    scan = judge(table, plans, f"SELECT name FROM {name}")
    assert not scan.ok and scan.reasons[0].code == "full_scan", scan.message()
    lookup = judge(table, plans, f"SELECT name FROM {name} WHERE id = 5")
    assert lookup.action == "allow", lookup.message()


def test_an_alias_does_not_hide_the_table(table: tuple[Any, str, str]) -> None:
    _, backend, name = table
    plans = PlanGuard(backend, full_scan_tables={name})
    verdict = judge(table, plans, f"SELECT x.name FROM {name} x")
    assert not verdict.ok and verdict.reasons[0].code == "full_scan", verdict.message()


def test_the_plan_carries_a_cost_and_rows_and_both_rules_work(
    table: tuple[Any, str, str],
) -> None:
    _, backend, name = table
    scan = judge(table, PlanGuard(backend, max_cost=1e9, max_rows=1e9), f"SELECT name FROM {name}")
    assert scan.action == "allow" and scan.estimate is not None
    assert scan.estimate.cost is not None and scan.estimate.cost > 0
    assert scan.estimate.rows is not None and scan.estimate.rows >= 1
    tight = PlanGuard(backend, max_cost=scan.estimate.cost / 10, max_rows=scan.estimate.rows / 10)
    deny = judge(table, tight, f"SELECT name FROM {name}")
    assert not deny.ok and {r.code for r in deny.reasons} == {"max_cost", "max_rows"}
    warn = PlanGuard(backend, max_cost=0.0001, on_exceed="warn")
    assert judge(table, warn, f"SELECT name FROM {name}").action == "warn"


def test_planning_changes_nothing(table: tuple[Any, str, str]) -> None:
    engine, backend, name = table
    judge(table, PlanGuard(backend, full_scan_tables={name}), f"SELECT name FROM {name}")
    with engine.connect() as conn:
        count = conn.exec_driver_sql(f"SELECT COUNT(*) FROM {name}").scalar()
    assert count == ROWS


def test_a_failing_explain_is_never_an_allowance(table: tuple[Any, str, str]) -> None:
    _engine, backend, name = table
    policy = Policy(dialect=ENGINES[backend][1], tables={name}, max_rows=10)
    decision = Guard(policy).check(f"SELECT name FROM {name}")
    broken = PlanGuard(backend, full_scan_tables={name}).check(
        decision, lambda statements: (_ for _ in ()).throw(RuntimeError("no"))
    )
    assert not broken.ok and broken.reasons[0].code == "plan_unavailable"


def test_the_mcp_server_refuses_a_scan_and_runs_a_lookup_on_postgres() -> None:
    from mcp import Client  # noqa: PLC0415

    from sqlguardllm.mcp_server import create_server  # noqa: PLC0415

    engine = sa.create_engine(url_for("postgresql"))
    name = f"sg_plan_{uuid4().hex[:10]}"
    with engine.begin() as conn:
        conn.exec_driver_sql(f"CREATE TABLE public.{name} (id INT PRIMARY KEY, name TEXT)")
        conn.exec_driver_sql(
            f"INSERT INTO public.{name} SELECT g, 'n' || g FROM generate_series(1, 3000) g"
        )
        conn.exec_driver_sql(f"ANALYZE public.{name}")
    try:
        policy = Policy(dialect="postgres", tables={f"public.{name}"}, max_rows=100)
        server = create_server(policy, engine, plan_full_scan={name})

        async def call(sql: str) -> Any:
            async with Client(server) as client:
                return await client.call_tool("query", {"sql": sql})

        scan = anyio.run(call, f"SELECT name FROM public.{name}")
        assert scan.is_error and f"{name} in full" in str(scan.content)
        lookup = anyio.run(call, f"SELECT name FROM public.{name} WHERE id = 7")
        assert not lookup.is_error and lookup.structured_content["rows"] == [["n7"]]
    finally:
        with engine.begin() as conn:
            conn.exec_driver_sql(f"DROP TABLE IF EXISTS public.{name}")
        engine.dispose()
