import concurrent.futures
import hashlib
import hmac
import sqlite3

import pytest

from sqlguardllm import session_limits
from sqlguardllm.session_limits import AggregateCohorts, RowBudgets


def test_row_budget_window_and_atomic_join_charge(monkeypatch: pytest.MonkeyPatch) -> None:
    now = 100.0
    monkeypatch.setattr(session_limits, "monotonic", lambda: now)
    budgets = RowBudgets({"a": 1, "b": 2}, window_seconds=10)
    assert not budgets.consume(None, ["a"], 1)
    assert budgets.consume("session", ["schema.a"], 1)
    assert not budgets.consume("session", ["a", "b"], 1)
    assert budgets.consume("session", ["b"], 2)
    now = 110.0
    assert budgets.consume("session", ["a", "b"], 1)


def test_exhausted_budget_checks_only_active_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    now = 100.0
    monkeypatch.setattr(session_limits, "monotonic", lambda: now)
    budgets = RowBudgets({"a": 1, "b": 2}, window_seconds=10)
    assert budgets.consume("reader", ["a", "b"], 1)
    assert budgets.exhausted("reader", ["db.a", "b"])
    assert not budgets.exhausted("reader", ["unknown", "b"])
    assert not budgets.exhausted("other", ["a"])
    now = 110.0
    assert not budgets.exhausted("reader", ["a"])


def test_parallel_results_cannot_overspend_the_same_budget() -> None:
    budgets = RowBudgets({"customers": 1}, window_seconds=60)
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        allowed = list(pool.map(lambda _: budgets.consume("same", ["customers"], 1), range(8)))
    assert sum(allowed) == 1


@pytest.mark.parametrize("dialect", ["postgres", "sqlite"])
def test_opt_in_offset_restriction_uses_the_parsed_statement(dialect: str) -> None:
    budgets = RowBudgets({"customers": 2}, window_seconds=60, reject_offset=True)
    tables = ["customers"]
    assert budgets.permits_offset("SELECT 'OFFSET 1' FROM customers", dialect, tables)
    assert budgets.permits_offset("SELECT id FROM customers LIMIT 1 OFFSET 0", dialect, tables)
    assert not budgets.permits_offset("SELECT id FROM customers LIMIT 1 OFFSET 1", dialect, tables)
    assert budgets.permits_offset("SELECT id FROM other LIMIT 1 OFFSET 1", dialect, ["other"])


@pytest.mark.parametrize("dialect", ["postgres", "sqlite"])
def test_keyset_rule_restricts_only_configured_range_reads(dialect: str) -> None:
    budgets = RowBudgets({"customers": 2}, 60, keyset_columns={"CUSTOMERS": "id"})
    sql = "SELECT c.id FROM customers AS c WHERE 1 <= (c.id) ORDER BY c.id LIMIT 1"
    assert not budgets.permits_keyset(sql, dialect, ["public.customers"])
    alias = "SELECT c.id AS cursor_id FROM customers c WHERE c.id > 1 ORDER BY cursor_id LIMIT 1"
    ordinal = "SELECT c.name, c.id FROM customers c WHERE c.id > 1 ORDER BY 2 LIMIT 1"
    for statement in (alias, ordinal):
        assert not budgets.permits_keyset(statement, dialect, ["customers"])
    assert budgets.permits_keyset(sql, dialect, ["other"])
    assert RowBudgets({"customers": 2}, 60).permits_keyset(sql, dialect, ["customers"])
    for sql in (
        "SELECT id FROM customers ORDER BY id LIMIT 1",
        "SELECT id FROM customers WHERE id = 1 ORDER BY id LIMIT 1",
        "SELECT id FROM customers WHERE id > 1 ORDER BY id",
        "SELECT id FROM customers WHERE id > 1 ORDER BY name, id LIMIT 1",
        "SELECT name AS first, id FROM customers WHERE id > 1 ORDER BY first LIMIT 1",
        "SELECT name, id FROM customers WHERE id > 1 ORDER BY 1 LIMIT 1",
        "SELECT id FROM customers WHERE name > 'A' ORDER BY id LIMIT 1",
        "SELECT id FROM customers WHERE EXISTS (SELECT 1 WHERE id > 1) ORDER BY id LIMIT 1",
    ):
        assert budgets.permits_keyset(sql, dialect, ["customers"])


@pytest.mark.parametrize("dialect", ["postgres", "sqlite"])
def test_composite_cursor_uses_the_same_session_allowance_as_one_column(dialect: str) -> None:
    budgets = RowBudgets(
        {"customers": 2}, 60, keyset_columns={"customers": "id"}, keyset_page_limit=1
    )

    def permits(predicate: str, session: str = "first") -> bool:
        sql = (
            f"SELECT c.id AS cursor_id, c.name FROM customers c WHERE {predicate} "
            "ORDER BY cursor_id, 2 LIMIT 1"
        )
        return budgets.permits_keyset(sql, dialect, ["customers"], lambda: session)

    assert permits("(c.name, c.id) > ('Ana', 1)")
    assert permits("(c.id, c.name) = (1, 'Ana')")
    assert permits("(c.id, c.name) > (1, 'Ana')")
    assert not permits("c.id > 1")
    assert permits("(1, 'Ana') < (c.id, c.name)", "second")
    assert not permits("(c.id, c.name) > (1, 'Ana')", "second")


@pytest.mark.parametrize(
    "columns", [{"other": "id"}, {"customers": "a.id"}, {"customers": "id", "CUSTOMERS": "id"}]
)
def test_keyset_config_rejects_ambiguous_or_unbudgeted_names(columns: dict[str, str]) -> None:
    with pytest.raises(ValueError, match="keyset_columns"):
        RowBudgets({"customers": 2}, 60, keyset_columns=columns)


@pytest.mark.parametrize("dialect", ["postgres", "sqlite"])
def test_fixed_aggregate_sources_require_plain_aggregate_projections(dialect: str) -> None:
    budgets = RowBudgets({"salaries": 2}, 60, fixed_aggregate_sources=["SALARIES"])
    direct = "SELECT COUNT(*) AS n, SUM(s.amount), AVG(s.amount) FROM salaries AS s"
    assert budgets.permits_aggregate_shape(direct, dialect, ["public.salaries"])
    assert budgets.permits_aggregate_shape("SELECT id FROM customers", dialect, ["customers"])
    for statement in (
        "SELECT SUM(amount) FROM salaries WHERE department = 'sales'",
        "SELECT COUNT(*) FROM salaries GROUP BY department",
        "SELECT SUM(CASE WHEN department = 'sales' THEN amount END) FROM salaries",
        "SELECT COUNT(*) FROM salaries s JOIN departments d ON s.department = d.name",
        "SELECT COUNT(*) FROM (SELECT amount FROM salaries) AS subset",
    ):
        assert not budgets.permits_aggregate_shape(statement, dialect, ["salaries"])


def test_fixed_aggregate_source_has_to_be_budgeted() -> None:
    with pytest.raises(ValueError, match="fixed_aggregate_sources"):
        RowBudgets({"customers": 2}, 60, fixed_aggregate_sources=["salaries"])


def test_session_page_allowance_is_atomic_and_resets(monkeypatch: pytest.MonkeyPatch) -> None:
    now = 100.0
    monkeypatch.setattr(session_limits, "monotonic", lambda: now)
    budgets = RowBudgets(
        {"customers": 10}, 60, keyset_columns={"customers": "id"}, keyset_page_limit=2
    )
    sql = "SELECT id FROM customers WHERE id > 1 ORDER BY id LIMIT 1"

    def reserve(session: str | None) -> bool:
        return budgets.permits_keyset(sql, "sqlite", ["customers"], lambda: session)

    assert not reserve(None)
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        assert sum(pool.map(reserve, ["one"] * 8)) == 2
    assert reserve("two")
    now = 160.0
    assert reserve("one")
    assert budgets.consume("one", ["customers"], 10)


def test_page_allowance_requires_configured_keys() -> None:
    with pytest.raises(ValueError, match="requires keyset_columns"):
        RowBudgets({"customers": 2}, 60, keyset_page_limit=1)


def test_aggregate_cohorts_compare_trusted_database_membership() -> None:
    history = AggregateCohorts({"report": 3}, window_seconds=60)

    def members(values: list[tuple[int, int]]) -> list[bytes]:
        return [
            hmac.digest(b"test-only-key", str(row_id).encode(), hashlib.sha256)
            for row_id, _ in values
        ]

    with sqlite3.connect(":memory:") as conn:
        conn.execute("CREATE TABLE report (id INTEGER PRIMARY KEY, amount INTEGER)")
        conn.executemany("INSERT INTO report VALUES (?, ?)", ((n, n * 10) for n in range(1, 13)))
        first = conn.execute("SELECT id, amount FROM report WHERE id <= ?", (6,)).fetchall()
        overlapping = conn.execute("SELECT id, amount FROM report WHERE id <= ?", (7,)).fetchall()
        threshold = conn.execute("SELECT id, amount FROM report WHERE id <= ?", (9,)).fetchall()
        independent = conn.execute("SELECT id, amount FROM report WHERE id > ?", (6,)).fetchall()
    assert history.admit("reader", "report", members(first)) is None
    assert history.admit("reader", "report", members(overlapping)) == "differencing"
    assert history.admit("reader", "report", members(threshold)) is None
    assert history.admit("reader", "report", members(independent)) is None
    assert history.admit("reader", "report", members(first)) == "differencing"
    assert history.admit("another-reader", "report", members(overlapping)) is None


def test_aggregate_cohort_history_refuses_unverifiable_or_full_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = 10.0
    monkeypatch.setattr(session_limits, "monotonic", lambda: now)
    history = AggregateCohorts(
        {"first": 1, "second": 1}, 10, max_members=2, max_cohorts=1, max_scopes=1
    )
    a, b, c = (bytes([i]) * 32 for i in range(3))
    assert history.admit("", "first", [a]) == "cohort_unavailable"
    assert history.admit("reader", "first", [a, a]) == "cohort_unavailable"
    assert history.admit("reader", "first", [b"raw identifier"]) == "cohort_unavailable"
    assert history.admit("reader", "first", [a, b, c]) == "cohort_unavailable"
    assert history.admit("reader", "first", [a]) is None
    assert history.admit("reader", "first", [a]) == "differencing"
    assert history.admit("reader", "first", [b]) == "cohort_unavailable"
    assert history.admit("reader", "second", [b]) == "cohort_unavailable"
    now += 10
    assert history.admit("reader", "second", [b]) is None


def test_concurrent_cohort_decisions_cannot_both_accept_the_same_members() -> None:
    history = AggregateCohorts({"report": 1}, 60)
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        decisions = list(
            pool.map(lambda _: history.admit("reader", "report", [bytes(32)]), range(8))
        )
    assert decisions.count(None) == 1
    assert decisions.count("differencing") == 7
