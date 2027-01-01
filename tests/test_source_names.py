"""Sources that share a name, on a real SQLite database and in other dialects.

The cases per dialect are in ``tests/corpus/source_names.yaml``.
"""

from __future__ import annotations

import sqlite3

import pytest

from sqlguardllm import Guard, Policy, ViolationCode

DIALECTS = [
    "postgres", "mysql", "mariadb", "tsql", "oracle", "sqlite", "duckdb", "snowflake", "bigquery",
    "trino", "clickhouse", "redshift", "databricks", "hana",
]  # fmt: skip


def guard(dialect: str, **options: object) -> Guard:
    values: dict[str, object] = {
        "dialect": dialect,
        "tables": ["customers", "branches", "invoices", "a.t", "b.t"],
        "hidden_columns": ["customers.email", "b.t.email"],
        "row_filters": {"invoices": "branch_id = 1"},
    }
    values.update(options)
    return Guard(Policy(**values))  # type: ignore[arg-type]


@pytest.mark.parametrize("dialect", DIALECTS)
@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM (SELECT 1 AS a) AS x, secrets x",
        "SELECT 1 FROM invoices UNION SELECT 1 FROM (SELECT 1 AS a) x, secrets x",
        "SELECT * FROM (SELECT 1 AS a) AS x JOIN invoices x ON 1 = 1",
        "SELECT * FROM (SELECT 1 AS a) AS secrets, LATERAL (SELECT * FROM secrets) AS y",
        "SELECT b.t.email FROM a.t, b.t",
        "WITH t AS (SELECT 1 AS a) SELECT (SELECT email FROM (SELECT 1 AS z) t) FROM customers t",
    ],
)
def test_a_shared_name_hides_nothing(dialect: str, sql: str) -> None:
    result = guard(dialect).check(sql)
    assert not result.ok, result.sql


@pytest.mark.parametrize("dialect", ["mysql", "mariadb", "clickhouse"])
def test_hidden_column_through_another_spelling_of_an_alias(dialect: str) -> None:
    result = guard(dialect).check("SELECT C.email FROM customers c")
    assert result.codes == {ViolationCode.HIDDEN_COLUMN}


@pytest.mark.parametrize("dialect", DIALECTS)
def test_masked_columns_are_protected_too(dialect: str) -> None:
    masked = guard(dialect, hidden_columns=[], masked_columns={"customers.email": "redact"})
    result = masked.check("SELECT x.email FROM customers x, (SELECT 1 AS a) x")
    assert not result.ok, result.sql


def test_no_table_allowlist_still_applies_row_filters() -> None:
    open_guard = guard("postgres", tables=None)
    assert not open_guard.check("SELECT * FROM (SELECT 1 AS a) AS x, invoices x").ok


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT x.email FROM customers x, (SELECT 1 AS a) x",
        "SELECT email FROM customers x, (SELECT 1 AS a) x",
        "SELECT x.email FROM branches x, customers x",
        "SELECT (SELECT c.email FROM (SELECT 1 AS a) c) FROM customers c",
        "SELECT (SELECT c.email FROM branches c) FROM customers c",
        "SELECT * FROM (SELECT 1 AS a) AS x, secrets x",
        "SELECT * FROM (SELECT 1 AS a) AS x, invoices x",
        'WITH "Secrets" AS (SELECT 1 AS a) SELECT * FROM Secrets',
    ],
)
def test_sqlite_never_returns_protected_data(sql: str) -> None:
    database = sqlite3.connect(":memory:")
    database.executescript(
        """
        create table customers(id, email); insert into customers values (1, 'PROTECTED');
        create table branches(id, name); insert into branches values (1, 'b');
        create table invoices(id, branch_id); insert into invoices values (1, 1), (2, 'PROTECTED');
        create table secrets(value); insert into secrets values ('PROTECTED');
        """
    )
    result = guard("sqlite").check(sql)
    rows = database.execute(result.sql).fetchall() if result.sql else []
    assert "PROTECTED" not in str(rows), result.sql
