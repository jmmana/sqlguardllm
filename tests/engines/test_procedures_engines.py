"""Allowlisted procedure calls really run on SQL Server (EXEC) and PostgreSQL (CALL).

The URLs and the opt-in rules are the ones of test_engines.py (SQLGUARD_MSSQL_URL,
SQLGUARD_PG_URL, SQLGUARD_REQUIRE_ENGINES=1).
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from typing import Any

import pytest

sa = pytest.importorskip("sqlalchemy")

from sqlguardllm import Guard, Policy, ViolationCode  # noqa: E402

CONTEXT = {"user": {"tenant_id": 7}}


def _engine(name: str, env: str) -> Any:
    url = os.environ.get(env)
    if not url:
        if os.environ.get("SQLGUARD_REQUIRE_ENGINES") == "1":
            pytest.fail(f"{name}: {env} not set")
        pytest.skip(f"{name}: {env} not set")
    return sa.create_engine(url, isolation_level="AUTOCOMMIT")


@pytest.fixture
def mssql() -> Iterator[Any]:
    eng = _engine("tsql", "SQLGUARD_MSSQL_URL")
    with eng.connect() as conn:
        conn.execute(sa.text("DROP PROCEDURE IF EXISTS dbo.sg_sales"))
        conn.execute(
            sa.text(
                "CREATE PROCEDURE dbo.sg_sales @region nvarchar(50), @year int, @tenant_id int "
                "AS SELECT @region AS region, @year AS yr, @tenant_id AS tenant_id"
            )
        )
    yield eng
    with eng.connect() as conn:
        conn.execute(sa.text("DROP PROCEDURE IF EXISTS dbo.sg_sales"))
    eng.dispose()


@pytest.fixture
def postgres() -> Iterator[Any]:
    eng = _engine("postgres", "SQLGUARD_PG_URL")
    with eng.connect() as conn:
        conn.execute(sa.text("DROP TABLE IF EXISTS sg_proc_log"))
        conn.execute(sa.text("DROP PROCEDURE IF EXISTS public.sg_bump(int, int)"))
        conn.execute(sa.text("CREATE TABLE sg_proc_log (tenant int, n int)"))
        conn.execute(
            sa.text(
                "CREATE PROCEDURE public.sg_bump(a int, tid int) LANGUAGE sql "
                "AS $$ INSERT INTO sg_proc_log VALUES (tid, a) $$"
            )
        )
    yield eng
    with eng.connect() as conn:
        conn.execute(sa.text("DROP PROCEDURE IF EXISTS public.sg_bump(int, int)"))
        conn.execute(sa.text("DROP TABLE IF EXISTS sg_proc_log"))
    eng.dispose()


def _tsql_guard() -> Guard:
    return Guard(
        Policy(
            dialect="tsql",
            procedures={
                "dbo.sg_sales": {
                    "params": {
                        "@region": "nvarchar(50)",
                        "@year": "int",
                        "@tenant_id": {"bind": "{user.tenant_id}"},
                    }
                }
            },
        )
    )


def test_exec_runs_with_the_tenant_taken_from_the_context(mssql: Any) -> None:
    result = _tsql_guard().check("EXEC dbo.sg_sales @region = N'Bogotá', @year = 2026", CONTEXT)
    assert result.ok, result.messages
    assert result.sql is not None
    with mssql.connect() as conn:
        rows = [tuple(r) for r in conn.execute(sa.text(result.sql)).fetchall()]
    assert rows == [("Bogotá", 2026, 7)]  # the N prefix kept the accent; tenant is the user's


def test_the_model_cannot_choose_the_tenant(mssql: Any) -> None:
    result = _tsql_guard().check(
        "EXEC dbo.sg_sales @region = N'x', @year = 2026, @tenant_id = 99", CONTEXT
    )
    assert not result.ok
    assert result.codes == {ViolationCode.PROCEDURE_PARAM_INVALID}


@pytest.mark.parametrize(
    "sql",
    [
        "EXEC dbo.other @a = 1",
        "EXEC sp_executesql N'SELECT 1'",
        "EXEC ('SELECT 1')",
        "EXEC dbo.sg_sales N'x', 2026",
    ],
)
def test_unlisted_dynamic_and_positional_calls_never_reach_the_server(mssql: Any, sql: str) -> None:
    assert not _tsql_guard().check(sql, CONTEXT).ok


def test_call_runs_on_postgres_and_binds_the_tenant(postgres: Any) -> None:
    guard = Guard(
        Policy(
            dialect="postgres",
            procedures={
                "public.sg_bump": {"params": {"a": "int", "tid": {"bind": "{user.tenant_id}"}}}
            },
        )
    )
    result = guard.check("CALL public.sg_bump(a => 5)", CONTEXT)
    assert result.ok, result.messages
    assert result.sql is not None
    with postgres.connect() as conn:
        conn.execute(sa.text(result.sql))
        rows = [tuple(r) for r in conn.execute(sa.text("SELECT tenant, n FROM sg_proc_log"))]
    assert rows == [(7, 5)]
    assert not guard.check("CALL public.sg_bump(a => 5, tid => 99)", CONTEXT).ok
    assert not guard.check("CALL public.sg_bump(5)", CONTEXT).ok
