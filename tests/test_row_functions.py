"""Functions that only make rows, written as a table, and recursion without ``RECURSIVE``."""

from __future__ import annotations

from typing import Any

import pytest

from sqlguardllm import Guard, Policy, ViolationCode

HIDDEN, TABLE = ViolationCode.HIDDEN_COLUMN, ViolationCode.TABLE_NOT_ALLOWED
JSON = "COLUMNS (v VARCHAR(99) PATH '$.note')"
RECURSIVE = (
    "WITH n(m) AS (SELECT 1 {dual} UNION ALL SELECT m + 1 FROM n WHERE m < 12) SELECT m FROM n"
)


def guard(dialect: str, **options: Any) -> Guard:
    return Guard(
        Policy(
            dialect=dialect,
            tables=["customers", "orders"],
            hidden_columns=["customers.ssn", "customers.medical"],
            masked_columns={"customers.email": "partial"},
            row_filters={"customers": "tenant_id = 1", "orders": "tenant_id = 1"},
            max_rows=50,
            **options,
        )
    )


@pytest.mark.parametrize(
    ("dialect", "sql"),
    [
        ("postgres", "SELECT n FROM generate_series(1, 12) AS n"),
        ("postgres", "SELECT n FROM pg_catalog.generate_series(1, 12) AS n"),
        (
            "postgres",
            "SELECT d FROM generate_series((SELECT MIN(day) FROM orders), now(), '1 day') d",
        ),
        ("postgres", "SELECT e.value FROM orders o CROSS JOIN jsonb_each_text(o.shares) e"),
        ("postgres", "SELECT e.value FROM orders, jsonb_each_text(shares) e"),
        ("postgres", "SELECT s FROM regexp_split_to_table('a b', ' ') s"),
        ("postgres", "SELECT * FROM jsonb_to_recordset('[]') AS x(a int)"),
        ("tsql", "SELECT value FROM STRING_SPLIT('a,b', ',')"),
        ("tsql", "SELECT o.id FROM orders o JOIN STRING_SPLIT('1,2', ',') s ON s.value = o.id"),
        ("tsql", "SELECT value FROM GENERATE_SERIES(1, 12)"),
        ("tsql", "SELECT a FROM OPENJSON('[]') WITH (a INT '$.a')"),
        ("mysql", f"SELECT j.v FROM JSON_TABLE('[]', '$[*]' {JSON}) AS j"),
        ("mariadb", f"SELECT j.v FROM JSON_TABLE('[]', '$[*]' {JSON}) AS j"),
        ("oracle", f"SELECT j.v FROM JSON_TABLE('[]', '$[*]' {JSON}) j"),
        ("tsql", RECURSIVE.format(dual="")),
        ("oracle", RECURSIVE.format(dual="FROM DUAL")),
    ],
)
def test_rows_from_arguments_are_allowed(dialect: str, sql: str) -> None:
    result = guard(dialect).check(sql)
    assert result.ok and result.sql, result.messages
    assert "RECURSIVE" not in result.sql
    assert ("orders" in sql) == ("tenant_id = 1" in result.sql)


@pytest.mark.parametrize("schema", [None, {"customers": ["id", "ssn", "email", "medical"]}])
@pytest.mark.parametrize(
    ("dialect", "sql"),
    [
        ("postgres", "SELECT e.value FROM customers c, jsonb_each_text(c.medical) e"),
        ("postgres", "SELECT e.value FROM customers c, jsonb_each_text(medical) e"),
        ("postgres", "SELECT e.value FROM customers c, jsonb_each_text(to_jsonb(c)) e"),
        ("postgres", "SELECT e.value FROM customers c, jsonb_each_text(to_jsonb(c.*)) e"),
        ("postgres", "SELECT e.value FROM customers c, jsonb_each_text(row_to_json(c)::jsonb) e"),
        ("postgres", "SELECT e.value FROM customers, jsonb_each_text(to_jsonb(customers)) e"),
        ("postgres", "SELECT n FROM customers c, generate_series(1, length(ssn)) n"),
        ("postgres", "SELECT s FROM customers c, string_to_table(email, '@') s"),
        ("postgres", "SELECT s FROM customers c, string_to_table(c.email, '@') s"),
        ("postgres", "SELECT (SELECT max(s) FROM string_to_table(ssn, '-') s) FROM customers"),
        (
            "postgres",
            "SELECT id FROM customers WHERE EXISTS (SELECT 1 FROM string_to_table(ssn, '-'))",
        ),
        ("tsql", "SELECT (SELECT MAX(value) FROM STRING_SPLIT(ssn, '-')) FROM customers"),
        ("tsql", "SELECT (SELECT MAX(value) FROM OPENJSON(medical)) FROM customers"),
        ("tsql", "SELECT id FROM customers WHERE EXISTS (SELECT 1 FROM STRING_SPLIT(email, '@'))"),
        ("tsql", "SELECT * FROM OPENJSON((SELECT ssn FROM customers FOR JSON PATH))"),
        ("mysql", f"SELECT j.v FROM customers c JOIN JSON_TABLE(medical, '$' {JSON}) j ON true"),
        ("mariadb", f"SELECT j.v FROM customers c, JSON_TABLE(c.medical, '$' {JSON}) j"),
        ("oracle", f"SELECT j.v FROM customers c, JSON_TABLE(medical, '$' {JSON}) j"),
        (
            "tsql",
            "WITH a AS (SELECT ssn AS v FROM customers UNION ALL SELECT v FROM a) SELECT v FROM a",
        ),
    ],
)
def test_their_arguments_are_checked(dialect: str, sql: str, schema: Any) -> None:
    assert HIDDEN in guard(dialect, schema=schema).check(sql).codes


@pytest.mark.parametrize(
    ("dialect", "sql"),
    [
        ("postgres", "SELECT * FROM staff_report()"),
        ("postgres", "SELECT * FROM public.generate_series(1, 2)"),
        ("postgres", "SELECT * FROM other.jsonb_each_text('{}')"),
        ("postgres", "SELECT * FROM \"Jsonb_Each_Text\"('{}')"),
        ("postgres", "SELECT * FROM openjson('[]')"),
        ("postgres", "SELECT * FROM generate_series(1, (SELECT MAX(salary) FROM employees)) n"),
        ("postgres", "SELECT * FROM jsonb_each_text((SELECT to_jsonb(k) FROM api_keys k))"),
        ("postgres", "SELECT * FROM ROWS FROM (generate_series(1, 2), staff_report()) f"),
        ("tsql", "SELECT * FROM dbo.STRING_SPLIT('a', ',')"),
        ("tsql", "SELECT * FROM OPENJSON((SELECT * FROM api_keys FOR JSON PATH))"),
        ("tsql", "SELECT * FROM jsonb_each_text('{}')"),
        ("oracle", "SELECT * FROM XMLTABLE('/a' PASSING x COLUMNS v VARCHAR2(9) PATH 'v')"),
        ("duckdb", "SELECT * FROM read_csv('x.csv')"),
        ("tsql", "WITH api_keys AS (SELECT * FROM api_keys) SELECT * FROM api_keys"),
        ("tsql", "WITH k AS (SELECT 1 AS id UNION ALL SELECT id FROM dbo.k) SELECT * FROM k"),
        ("tsql", "WITH a AS (SELECT * FROM b), b AS (SELECT 1 AS x) SELECT * FROM a"),
        ("tsql", "WITH [K] AS (SELECT 1 AS id UNION ALL SELECT id FROM k) SELECT * FROM [K]"),
        ("postgres", "WITH k AS (SELECT 1 AS id UNION ALL SELECT id FROM k) SELECT * FROM k"),
    ],
)
def test_everything_else_is_still_a_table(dialect: str, sql: str) -> None:
    assert TABLE in guard(dialect).check(sql).codes


def rewritten(dialect: str, sql: str) -> str:
    result = guard(dialect).check(sql)
    assert result.ok and result.sql, result.messages
    return result.sql


@pytest.mark.parametrize(
    ("dialect", "sql", "kept", "order"),
    [
        (
            "tsql",
            "SELECT TOP 20 PERCENT id FROM orders ORDER BY day DESC, id",
            "TOP 20 PERCENT",
            "",
        ),
        ("tsql", "SELECT TOP 20 PERCENT id FROM orders ORDER BY id DESC", "20 PERCENT", "1 DESC"),
        ("tsql", "SELECT TOP 5 PERCENT * FROM orders ORDER BY id", "TOP 5 PERCENT", "id"),
        (
            "tsql",
            "SELECT TOP 5 WITH TIES a.id, b.id, COUNT(*) FROM orders a JOIN orders b ON a.id = b.id"
            " GROUP BY a.id, b.id ORDER BY COUNT(*) DESC, a.id",
            "TOP 5 WITH TIES",
            "3 DESC, 1",
        ),
        (
            "postgres",
            "SELECT id, COUNT(*) AS n FROM orders GROUP BY id ORDER BY n DESC"
            " FETCH FIRST 3 ROWS WITH TIES",
            "FETCH FIRST 3 ROWS WITH TIES",
            "2 DESC",
        ),
    ],
)
def test_a_percentage_or_ties_keep_their_meaning(
    dialect: str, sql: str, kept: str, order: str
) -> None:
    written = rewritten(dialect, sql)
    assert kept in written
    assert ("TOP 50 *" if dialect == "tsql" else "LIMIT 50") in written  # the limit of the policy
    outside = written.partition("sqlguard_rows")[2].removesuffix(" LIMIT 50")
    assert outside == (f" ORDER BY {order}" if order else "")


def test_the_columns_of_a_wrapped_query_have_different_names() -> None:
    written = rewritten(
        "tsql", "SELECT TOP 5 PERCENT a.id, b.id, a.id + 1 FROM orders a, orders b ORDER BY a.id"
    )
    assert "AS [id_2]" in written and "AS [column_3]" in written


def test_words_each_engine_knows() -> None:
    written = rewritten(
        "tsql", "SELECT APPROX_COUNT_DISTINCT(id) FROM orders WHERE day > {d '2026-01-01'}"
    )
    assert "APPROX_COUNT_DISTINCT(id)" in written and "CAST('2026-01-01' AS DATE)" in written
    written = rewritten("oracle", "SELECT id FROM orders MINUS SELECT id FROM customers")
    assert " MINUS SELECT" in written and "EXCEPT" not in written
    assert "TABLESAMPLE" in rewritten("postgres", "SELECT id FROM orders TABLESAMPLE SYSTEM (10)")


@pytest.mark.parametrize(
    "source",
    ["orders (NOLOCK)", "dbo.orders (nolock) o", "orders o (NOLOCK)", "[orders] (READPAST) AS o"],
)
def test_a_sql_server_hint_without_with_is_not_a_function(source: str) -> None:
    policy = Policy(
        dialect="tsql",
        tables=["orders"],
        default_schema="dbo",
        row_filters={"orders": "tenant_id = {tenant}"},
    )
    result = Guard(policy).check(f"SELECT id FROM {source}", {"tenant": 1})
    assert result.ok and result.sql, result.messages
    assert "WITH (" in result.sql and "tenant_id = 1" in result.sql


@pytest.mark.parametrize(
    "source",
    [
        "secrets (NOLOCK)",
        "secrets s (NOLOCK)",
        "orders (id)",
        "orders ([NOLOCK])",
        "orders (TABLOCKX)",
    ],
)
def test_the_hint_does_not_open_another_table_or_a_function(source: str) -> None:
    policy = Policy(dialect="tsql", tables=["orders"], default_schema="dbo")
    assert not Guard(policy).check(f"SELECT 1 AS n FROM {source}").ok
