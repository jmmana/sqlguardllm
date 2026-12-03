"""Plan reading and PlanGuard (#292): recorded plans, the rules, and what is explained."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import pytest

from sqlguardllm import CheckResult, Guard, Policy
from sqlguardllm._cost import ENGINES, CostEstimate, explain_statements, parse_plan
from sqlguardllm.plan import PlanGuard, PlanVerdict

PLANS = Path(__file__).parent / "data" / "plans"
OLD = Path(__file__).parent / "data"


def text(name: str) -> str:
    return ((PLANS / name) if (PLANS / name).exists() else (OLD / name)).read_text(encoding="utf-8")


def allowed(sql: str = "SELECT id FROM plan_t") -> CheckResult:
    return CheckResult(ok=True, sql=sql)


def runner(name: str, calls: list[Sequence[str]] | None = None):  # type: ignore[no-untyped-def]
    def run(statements: Sequence[str]) -> str:
        if calls is not None:
            calls.append(statements)
        return text(name)

    return run


# --- reading plans -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("engine", "name", "cost", "rows", "scans"),
    [
        ("postgresql", "postgres17_scan.json", 309.0, 20000.0, [("plan_t", True)]),
        ("postgresql", "postgres17_index.json", 8.3, 1.0, [("plan_t", False)]),
        ("postgresql", "postgres17_join.json", 16.76, 99.0, [("plan_t", False)] * 2),
        ("mysql", "plan_mysql8_join.json", 1.7, 3.0, [("b", True), ("a", True)]),
        ("duckdb", "duckdb_scan.json", None, 20000.0, [("plan_t", True)]),
        ("duckdb", "duckdb_index.json", None, 445.0, [("plan_t", True)]),
        ("sqlite", "sqlite_scan.txt", None, None, [("plan_t", True)]),
        ("sqlite", "sqlite_pk.txt", None, None, [("plan_t", False)]),
        ("sqlite", "sqlite_index.txt", None, None, [("plan_t", False)]),
        ("sqlite", "sqlite_covering.txt", None, None, [("plan_t", True)]),
        ("sqlite", "sqlite_join.txt", None, None, [("a", True), ("b", False)]),
        ("mssql", "mssql_scan.xml", 0.0732, 20000.0, [("o", True)]),
        ("mssql", "mssql_seek.xml", 0.0032831, 1.0, [("plan_t", False)]),
    ],
)
def test_recorded_plans(
    engine: str, name: str, cost: float | None, rows: float | None, scans: list[tuple[str, bool]]
) -> None:
    got = parse_plan(engine, text(name))
    assert (got.cost, got.rows) == (cost, rows)
    assert [(s.name, s.full) for s in got.scans] == scans


@pytest.mark.parametrize(
    ("engine", "bad"),
    [
        ("postgresql", "not json"),
        ("postgresql", "[]"),
        ("mysql", "{}"),
        ("duckdb", "{}"),
        ("duckdb", "[]"),
        ("sqlite", "   "),
        ("mssql", "<not xml"),
        ("mssql", "<ShowPlanXML/>"),
        ("oracle", "x"),
    ],
)
def test_unreadable_plans_raise(engine: str, bad: str) -> None:
    with pytest.raises(ValueError):
        parse_plan(engine, bad)


def test_a_plan_with_a_doctype_is_refused_not_expanded() -> None:
    bomb = (
        '<!DOCTYPE x [<!ENTITY a "aaaa">]>'
        '<ShowPlanXML><StmtSimple StatementSubTreeCost="1"/></ShowPlanXML>'
    )
    with pytest.raises(ValueError, match="DOCTYPE"):
        parse_plan("mssql", bomb)


def test_explain_statements_never_analyze() -> None:
    for engine in ENGINES:
        statements = explain_statements(engine, "SELECT 1")
        assert statements is not None and "ANALYZE" not in " ".join(statements).upper()
    assert explain_statements("mssql", "SELECT 1") == [
        "SET SHOWPLAN_XML ON",
        "SELECT 1",
        "SET SHOWPLAN_XML OFF",
    ]
    assert explain_statements("oracle", "SELECT 1") is None


def test_the_first_versions_names_and_equality_still_work() -> None:
    from sqlguardllm._cost import explain_statement, parse_plan_cost  # noqa: PLC0415

    assert parse_plan_cost("postgresql", text("plan_postgres16.json")) == CostEstimate(17.5, 143.0)
    assert explain_statement("postgresql", "SELECT 1") == "EXPLAIN (FORMAT JSON) SELECT 1"
    assert explain_statement("sqlite", "SELECT 1") is None


# --- PlanGuard construction --------------------------------------------------------------


@pytest.mark.parametrize(
    ("engine", "kwargs", "message"),
    [
        ("oracle", {"max_cost": 1}, "supported for"),
        ("sqlite", {"max_cost": 1}, "no cost"),
        ("sqlite", {"max_rows": 1}, "no rows"),
        ("duckdb", {"max_cost": 1}, "no cost"),
        ("postgresql", {}, "set max_cost"),
        ("postgresql", {"max_cost": 0}, "positive"),
        ("postgresql", {"max_rows": True}, "positive"),
        ("postgresql", {"max_cost": 1, "on_exceed": "ignore"}, "on_exceed"),
    ],
)
def test_bad_configuration_is_refused_at_startup(
    engine: str, kwargs: dict[str, object], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        PlanGuard(engine, **kwargs)  # type: ignore[arg-type]


def test_sqlite_can_watch_full_scans_without_a_cost() -> None:
    PlanGuard("sqlite", full_scan_tables=["plan_t"])  # no error: scans need no cost


# --- what is explained -------------------------------------------------------------------


def test_only_a_query_the_guard_allowed_can_be_planned() -> None:
    plans = PlanGuard("postgresql", max_cost=100)
    with pytest.raises(ValueError, match="allowed"):
        plans.check(CheckResult(ok=False), runner("postgres17_scan.json"))
    with pytest.raises(ValueError, match="allowed"):
        plans.statements(CheckResult(ok=True, sql=None))


def test_the_explained_sql_is_the_rewritten_one_with_filter_and_limit() -> None:
    policy = Policy(
        dialect="postgres",
        tables=["plan_t"],
        row_filters={"plan_t": "grp IN ({user.groups})"},
        max_rows=50,
    )
    decision = Guard(policy).check("SELECT id FROM plan_t", {"user": {"groups": [3, 4]}})
    assert decision.ok
    calls: list[Sequence[str]] = []
    PlanGuard("postgresql", max_cost=1e9).check(decision, runner("postgres17_scan.json", calls))
    (statements,) = calls
    explained = statements[0]
    assert explained == f"EXPLAIN (FORMAT JSON) {decision.sql}"
    assert "grp IN (3, 4)" in explained and "LIMIT 50" in explained


# --- the rules ---------------------------------------------------------------------------


def test_cost_and_rows_deny_or_warn() -> None:
    scan = runner("postgres17_scan.json")
    deny = PlanGuard("postgresql", max_cost=100, max_rows=1000).check(allowed(), scan)
    assert not deny.ok and deny.action == "deny"
    assert {r.code for r in deny.reasons} == {"max_cost", "max_rows"}
    assert deny.estimate == CostEstimate(309.0, 20000.0)
    warn = PlanGuard("postgresql", max_cost=100, on_exceed="warn").check(allowed(), scan)
    assert warn.ok and warn.action == "warn" and warn.reasons[0].code == "max_cost"
    fine = PlanGuard("postgresql", max_cost=1e6, max_rows=1e6).check(allowed(), scan)
    assert fine.ok and fine.action == "allow" and fine.reasons == ()


def test_full_scan_refuses_a_scan_and_allows_an_indexed_lookup() -> None:
    plans = PlanGuard("postgresql", full_scan_tables={"plan_t"})
    scan = plans.check(allowed(), runner("postgres17_scan.json"))
    assert not scan.ok and scan.reasons[0].code == "full_scan"
    assert "plan_t is read in full" in scan.message()
    assert plans.check(allowed(), runner("postgres17_index.json")).action == "allow"
    other = PlanGuard("postgresql", full_scan_tables={"orders"})
    assert other.check(allowed(), runner("postgres17_scan.json")).action == "allow"


def test_full_scan_matches_a_qualified_name() -> None:
    plans = PlanGuard("postgresql", full_scan_tables={"public.plan_t"})
    assert not plans.check(allowed(), runner("postgres17_scan.json")).ok


def test_sqlite_aliases_are_resolved_through_the_sql() -> None:
    sql = "SELECT a.id FROM plan_t a JOIN other b ON b.id = a.grp"
    plans = PlanGuard("sqlite", full_scan_tables={"plan_t"})
    assert not plans.check(allowed(sql), runner("sqlite_join.txt")).ok  # `a` is plan_t, scanned
    assert plans.check(allowed(sql), runner("sqlite_pk.txt")).action == "allow"
    watching_b = PlanGuard("sqlite", full_scan_tables={"other"})
    assert watching_b.check(allowed(sql), runner("sqlite_join.txt")).action == "allow"  # b: SEARCH


def test_mysql_aliases_are_resolved_too() -> None:
    sql = "SELECT a.id FROM plan_t AS a JOIN plan_t AS b ON b.id = a.id"
    plans = PlanGuard("mysql", full_scan_tables={"plan_t"})
    assert not plans.check(allowed(sql), runner("plan_mysql8_join.json")).ok


def test_a_failing_or_unreadable_plan_is_never_an_allowance() -> None:
    def boom(statements: Sequence[str]) -> str:
        raise RuntimeError("password=hunter2 is wrong")

    deny = PlanGuard("postgresql", max_cost=100).check(allowed(), boom)
    assert not deny.ok and deny.reasons[0].code == "plan_unavailable"
    assert "hunter2" not in deny.message() and "RuntimeError" in deny.message()
    warn = PlanGuard("postgresql", max_cost=100, on_exceed="warn").check(allowed(), boom)
    assert warn.ok and warn.action == "warn"
    garbage = PlanGuard("postgresql", max_cost=100).check(allowed(), lambda _s: "not json")
    assert not garbage.ok and garbage.estimate is None


def test_a_missing_metric_is_reported_not_skipped() -> None:
    # A stand-in: a duckdb plan has no cost, but a caller could still pass a postgres-only rule.
    from sqlguardllm._cost import Scan  # noqa: PLC0415
    from sqlguardllm.plan import evaluate  # noqa: PLC0415

    reasons = evaluate(CostEstimate(None, None, (Scan("t", False),)), max_cost=1, max_rows=1)
    assert [r.code for r in reasons] == ["plan_unavailable", "plan_unavailable"]


def test_a_verdict_never_holds_the_sql() -> None:
    sql = "SELECT secret_col FROM plan_t WHERE token = 'abc-123'"
    verdict = PlanGuard("postgresql", max_cost=1).check(
        allowed(sql), runner("postgres17_scan.json")
    )
    assert isinstance(verdict, PlanVerdict)
    assert "secret_col" not in repr(verdict.reasons) and "abc-123" not in verdict.message()
