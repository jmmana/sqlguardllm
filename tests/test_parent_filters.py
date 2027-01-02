"""Row filters that go through a parent table: ``column IN (SELECT key FROM parent_table)``."""

from __future__ import annotations

import sqlite3

import pytest

from sqlguardllm import Guard, Policy, PolicyError, ViolationCode

FILTERS = {
    "invoices": "company = {user.company}",
    "lines": "invoice_id IN (SELECT id FROM invoices)",
    "serials": "line_id IN (SELECT id FROM lines)",
}


def _policy(**changes: object) -> Policy:
    values: dict[str, object] = {
        "dialect": "sqlite",
        "tables": ["invoices", "lines", "serials", "items"],
        "row_filters": FILTERS,
    }
    return Policy(**{**values, **changes})  # type: ignore[arg-type]


@pytest.fixture
def database() -> sqlite3.Connection:
    db = sqlite3.connect(":memory:")
    db.executescript("""
        CREATE TABLE invoices (id, company); CREATE TABLE lines (id, invoice_id, amount);
        CREATE TABLE serials (line_id, serial); CREATE TABLE items (id);
        INSERT INTO invoices VALUES (1, 1), (2, 2), (3, 1), (4, NULL);
        INSERT INTO lines VALUES (10, 1, 5), (11, 2, 7), (12, 3, 9), (13, 4, 11), (14, NULL, 13);
        INSERT INTO serials VALUES (10, 'a'), (11, 'b'), (12, 'c'), (13, 'd');
    """)
    return db


def _run(db: sqlite3.Connection, sql: str, company: object = 1) -> list[tuple[object, ...]]:
    result = Guard(_policy()).check(sql, {"user": {"company": company}})
    assert result.ok and result.sql, result.messages
    return sorted(db.execute(result.sql).fetchall())


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        ("SELECT amount FROM lines", [(5,), (9,)]),
        ("SELECT serial FROM serials", [("a",), ("c",)]),
        ("SELECT SUM(l.amount) FROM lines l JOIN invoices i ON i.id = l.invoice_id", [(14,)]),
        ("SELECT amount FROM lines WHERE 1 = 1 OR invoice_id = 2", [(5,), (9,)]),
        ("SELECT a.amount FROM lines a WHERE a.id IN (SELECT id FROM lines)", [(5,), (9,)]),
        ("WITH x AS (SELECT * FROM lines) SELECT amount FROM x", [(5,), (9,)]),
        ("SELECT amount FROM lines UNION SELECT amount FROM lines", [(5,), (9,)]),
    ],
)
def test_the_lines_follow_their_invoice(
    database: sqlite3.Connection, sql: str, expected: list[tuple[object, ...]]
) -> None:
    assert _run(database, sql) == expected


def test_the_other_company_gets_its_own_lines(database: sqlite3.Connection) -> None:
    assert _run(database, "SELECT amount FROM lines", 2) == [(7,)]
    assert _run(database, "SELECT amount FROM lines", None) == []


@pytest.mark.parametrize(
    "sql",
    [
        "WITH invoices AS (SELECT 2 AS id, 1 AS company) SELECT amount FROM lines",
        "WITH INVOICES AS (SELECT 2 AS id, 1 AS company) SELECT amount FROM lines",
        "WITH lines AS (SELECT 11 AS id, 1 AS invoice_id) SELECT serial FROM serials",
        "SELECT * FROM (WITH invoices AS (SELECT 2 AS id, 1 AS company) SELECT amount FROM lines)",
        "WITH invoices(id, company) AS (SELECT 2, 1) SELECT (SELECT MAX(amount) FROM lines)",
    ],
)
def test_the_query_can_not_invent_the_parent_table(sql: str) -> None:
    result = Guard(_policy()).check(sql, {"user": {"company": 1}})
    assert ViolationCode.TABLE_NOT_ALLOWED in result.codes


def test_the_parent_table_can_stay_closed() -> None:
    filters = {"lines": "invoice_id IN (SELECT id FROM invoices)", "invoices": "company = {c}"}
    with pytest.raises(PolicyError, match="not in the allowed tables"):
        Guard(_policy(tables=["lines"], row_filters=filters))


def test_the_context_is_still_needed() -> None:
    result = Guard(_policy()).check("SELECT serial FROM serials", {})
    assert result.codes == {ViolationCode.MISSING_CONTEXT} or ViolationCode.MISSING_CONTEXT in (
        result.codes
    )


@pytest.mark.parametrize("dialect", ["postgres", "mysql", "tsql", "oracle", "hana", "mariadb"])
def test_each_dialect_writes_the_parent_filter(dialect: str) -> None:
    result = Guard(_policy(dialect=dialect)).check(
        "SELECT amount FROM lines", {"user": {"company": "a'b"}}
    )
    assert result.ok and result.sql
    flat = result.sql.replace('"', "").replace("`", "").lower()
    assert "invoice_id in (select sqlguard_parent_1.id from invoices" in flat
    assert "sqlguard_parent_1.company = 'a''b'" in flat


@pytest.mark.parametrize(
    "template",
    [
        "invoice_id IN (SELECT id FROM invoices WHERE company = 1)",
        "invoice_id NOT IN (SELECT id FROM invoices)",
        "NOT (invoice_id IN (SELECT id FROM invoices))",
        "invoice_id IN (SELECT * FROM invoices)",
        "invoice_id IN (SELECT MAX(id) FROM invoices)",
        "invoice_id IN (SELECT id FROM invoices i)",
        "invoice_id IN (SELECT id FROM invoices LIMIT 1)",
        "invoice_id IN (SELECT id FROM invoices UNION SELECT 1)",
        "invoice_id IN (SELECT id FROM invoices, items)",
        "invoice_id = (SELECT id FROM invoices)",
        "EXISTS (SELECT 1 FROM invoices)",
        "invoice_id IN (SELECT id FROM items)",  # without a filter of its own
        "invoice_id IN (SELECT id FROM lines)",  # itself
    ],
)
def test_any_other_subquery_is_refused_when_the_policy_loads(template: str) -> None:
    with pytest.raises(PolicyError):
        Guard(_policy(row_filters={**FILTERS, "lines": template}))


def test_filters_that_read_each_other_are_refused() -> None:
    circle = {
        "invoices": "id IN (SELECT invoice_id FROM lines)",
        "lines": "invoice_id IN (SELECT id FROM invoices)",
    }
    with pytest.raises(PolicyError, match="read each other"):
        Guard(_policy(row_filters=circle))
