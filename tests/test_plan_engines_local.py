"""PlanGuard on real SQLite and DuckDB engines (#292): the plans are asked of the engine itself."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

sa = pytest.importorskip("sqlalchemy")

from sqlguardllm import Guard, Policy  # noqa: E402
from sqlguardllm.plan import PlanGuard, sqlalchemy_runner  # noqa: E402

SETUP = [
    "CREATE TABLE plan_t (id INTEGER PRIMARY KEY, name TEXT, grp INTEGER)",
    "CREATE TABLE other (id INTEGER PRIMARY KEY, v INTEGER)",
    "CREATE INDEX plan_idx ON plan_t (grp)",
]


def make(url: str) -> Any:
    engine = sa.create_engine(url)
    with engine.begin() as conn:
        for statement in SETUP:
            conn.exec_driver_sql(statement)
        conn.exec_driver_sql(
            "INSERT INTO plan_t SELECT value, 'n' || value, value % 50 FROM "
            "(WITH RECURSIVE s(value) AS (SELECT 1 UNION ALL SELECT value + 1 FROM s "
            "WHERE value < 2000) SELECT value FROM s)"
            if "sqlite" in url
            else "INSERT INTO plan_t SELECT range, 'n' || range, range % 50 FROM range(1, 2001)"
        )
    return engine


@pytest.fixture(params=["sqlite", "duckdb"])
def engine(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Any]:
    if request.param == "duckdb":
        pytest.importorskip("duckdb_engine")
    url = (
        f"sqlite:///{tmp_path / 'p.db'}"
        if request.param == "sqlite"
        else f"duckdb:///{tmp_path / 'p.duckdb'}"
    )
    built = make(url)
    yield built
    built.dispose()


def verdict(engine: Any, plans: PlanGuard, sql: str, policy: Policy) -> Any:
    decision = Guard(policy).check(sql)
    assert decision.ok, decision.violations
    with engine.connect() as conn:
        result = plans.check(decision, sqlalchemy_runner(conn))
        conn.rollback()
    return result


def policy(dialect: str) -> Policy:
    return Policy(dialect=dialect, tables=["plan_t", "other"], max_rows=1000)


def test_a_full_scan_is_seen_on_the_real_engine(engine: Any) -> None:
    dialect = engine.dialect.name
    plans = PlanGuard(dialect, full_scan_tables={"plan_t"})
    scan = verdict(engine, plans, "SELECT name FROM plan_t", policy(dialect))
    assert not scan.ok and scan.reasons[0].code == "full_scan", scan.message()
    other = PlanGuard(dialect, full_scan_tables={"other"})
    assert verdict(engine, other, "SELECT name FROM plan_t", policy(dialect)).action == "allow"


def test_an_indexed_lookup_is_not_a_full_scan_on_sqlite(tmp_path: Path) -> None:
    built = make(f"sqlite:///{tmp_path / 'i.db'}")
    plans = PlanGuard("sqlite", full_scan_tables={"plan_t"})
    for sql in ("SELECT name FROM plan_t WHERE id = 5", "SELECT name FROM plan_t WHERE grp = 5"):
        assert verdict(built, plans, sql, policy("sqlite")).action == "allow", sql
    built.dispose()


def test_aliases_are_resolved_on_the_real_sqlite(tmp_path: Path) -> None:
    built = make(f"sqlite:///{tmp_path / 'a.db'}")
    plans = PlanGuard("sqlite", full_scan_tables={"plan_t"})
    sql = "SELECT a.id FROM plan_t a JOIN other o ON o.id = a.grp"
    got = verdict(built, plans, sql, policy("sqlite"))
    assert not got.ok and got.reasons[0].detail == "plan_t is read in full"
    built.dispose()


def test_duckdb_reports_rows_and_the_rows_rule_works(tmp_path: Path) -> None:
    pytest.importorskip("duckdb_engine")
    built = make(f"duckdb:///{tmp_path / 'r.duckdb'}")
    deny = verdict(
        built, PlanGuard("duckdb", max_rows=100), "SELECT name FROM plan_t", policy("duckdb")
    )
    assert not deny.ok and deny.reasons[0].code == "max_rows" and deny.estimate is not None
    assert deny.estimate.rows == 2000
    fine = verdict(
        built, PlanGuard("duckdb", max_rows=10_000), "SELECT name FROM plan_t", policy("duckdb")
    )
    assert fine.action == "allow"
    built.dispose()


def test_the_check_runs_nothing_and_changes_nothing(engine: Any) -> None:
    plans = PlanGuard(engine.dialect.name, full_scan_tables={"plan_t"})
    before = _count(engine)
    verdict(engine, plans, "SELECT name FROM plan_t", policy(engine.dialect.name))
    assert _count(engine) == before


def _count(engine: Any) -> int:
    with engine.connect() as conn:
        return int(conn.exec_driver_sql("SELECT COUNT(*) FROM plan_t").scalar())
