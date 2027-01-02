"""The reads and changes that the review of 1.6.0 found."""

from __future__ import annotations

import sqlite3
from typing import Any

import pytest

from sqlguardllm import Guard, Policy


def check(sql: str, context: dict[str, Any] | None = None, **policy: Any) -> Any:
    return Guard(Policy.from_dict(policy)).check(sql, context or {})


HIDDEN: dict[str, Any] = {"tables": ["customers"], "hidden_columns": ["customers.email"]}


@pytest.mark.parametrize("protect", ["hidden_columns", "masked_columns"])
@pytest.mark.parametrize(
    "sql",
    [
        "SELECT c.to_jsonb FROM customers c",
        'SELECT c."to_jsonb" FROM customers c',
        "SELECT customers.row_to_json FROM customers",
        "SELECT c.json_agg FROM customers c",
        "SELECT id FROM customers c WHERE CAST(c.to_json AS TEXT) LIKE '%ann%'",
        "SELECT id FROM customers c ORDER BY c.concat",
        "SELECT id FROM customers c WHERE EXISTS (SELECT 1 WHERE CAST(c.hstore AS TEXT) <> '')",
    ],
)
def test_postgres_functions_written_as_columns(sql: str, protect: str) -> None:
    columns = {"customers.email": "redact"} if protect == "masked_columns" else ["customers.email"]
    result = check(sql, dialect="postgres", tables=["customers"], **{protect: columns})
    assert [v.code.value for v in result.violations] == ["hidden_column"]


def test_with_the_schema_any_other_function_is_refused_too() -> None:
    policy = {**HIDDEN, "dialect": "postgres", "schema": {"customers": ["id", "min", "email"]}}
    assert not check("SELECT c.my_function FROM customers c", **policy).ok
    assert check("SELECT c.id, c.min, c.ctid FROM customers c", **policy).ok


@pytest.mark.parametrize(
    ("dialect", "value"),
    [
        ("postgres", "CAST(c.to_jsonb AS TEXT)"),
        ("postgres", "c.concat"),
        ("mysql", "c.EMAIL"),
        ("mysql", "`émail`"),
        ("tsql", "[email ]"),
        ("sqlite", "rowid"),
    ],
)
def test_a_write_cannot_copy_a_hidden_column(dialect: str, value: str) -> None:
    writes = {"tables": {"customers": {"update": ["note"]}}, "max_rows": 5}
    guard = Guard(Policy.from_dict({**HIDDEN, "dialect": dialect, "writes": writes}))
    target = "customers" if dialect == "tsql" else "customers AS c"
    result = guard.check_write(f"UPDATE {target} SET note = {value} WHERE id = 1", {})
    assert "hidden_column" in [v.code.value for v in result.violations]
    assert guard.check_write(f"UPDATE {target} SET note = name WHERE id = 1", {}).ok


@pytest.mark.parametrize(
    ("dialect", "column"),
    [
        ("tsql", "[email ]"),
        ("tsql", "c.[email  ]"),
        ("tsql", "[\uff45\uff4d\uff41\uff49\uff4c]"),
        ("tsql", "c.IDENTITYCOL"),
        ("mysql", "`émail`"),
        ("mariadb", "c.`emaİl`"),
        ("sqlite", "rowid"),
        ("sqlite", "c._rowid_"),
    ],
)
def test_other_names_of_a_hidden_column(dialect: str, column: str) -> None:
    assert not check(f"SELECT {column} FROM customers c", dialect=dialect, **HIDDEN).ok


def test_hidden_names_with_accents_and_visible_ones() -> None:
    policy = {"dialect": "mysql", "tables": ["c"], "hidden_columns": ["c.teléfono"]}
    assert not check("SELECT telefono FROM c", **policy).ok
    assert check("SELECT `año`, dirección, `Nº` FROM c", **policy).ok
    assert check("SELECT [Nº], [Año] FROM customers", dialect="tsql", **HIDDEN).ok
    assert check("SELECT rowid FROM customers", dialect="duckdb", **HIDDEN).ok


@pytest.mark.parametrize(
    "value",
    [
        "SUM(CASE WHEN name = 'Ann' THEN salary END)",
        "SUM(salary * (name = 'Ann'))",
        "COUNT(CASE WHEN name = 'Ann' AND salary > 900 THEN 1 END)",
        "STRING_AGG(name, ',')",
        "ARRAY_AGG(salary)",
        "ANY_VALUE(salary)",
        "MAX(name || salary)",
        "MAX(CAST(e AS TEXT))",
        "MAX(CAST(e.to_json AS TEXT))",
    ],
)
@pytest.mark.parametrize(
    "where", ["SELECT {} FROM emp e", "SELECT COUNT(*) FROM emp e HAVING {} > '1'"]
)
def test_an_aggregate_describes_the_group(value: str, where: str) -> None:
    policy = {"dialect": "postgres", "tables": ["emp"], "aggregate_only": {"emp": 5}}
    result = check(where.format(value), **policy)
    assert [v.code.value for v in result.violations] == ["aggregate_required"]


def test_usual_aggregates_still_pass() -> None:
    policy = {"dialect": "postgres", "tables": ["emp"], "aggregate_only": {"emp": 5}}
    sql = (
        "SELECT dept, COUNT(DISTINCT id), ROUND(AVG(salary), 2), SUM(price * units), "
        "SUM(COALESCE(bonus, 0)) / COUNT(*), MAX(salary), STDDEV(CAST(salary AS NUMERIC)) "
        "FROM emp GROUP BY dept ORDER BY SUM(salary) DESC"
    )
    assert check(sql, **policy).ok


@pytest.fixture
def shop() -> Any:
    connection = sqlite3.connect(":memory:")
    connection.executescript(
        "CREATE TABLE t (name TEXT, b INT); INSERT INTO t VALUES ('a', 1), ('b', 1), ('c', 2);"
    )
    yield connection
    connection.close()


@pytest.mark.parametrize("dialect", ["sqlite", "postgres", "duckdb"])
def test_what_follows_a_query_in_parentheses_is_kept(shop: Any, dialect: str) -> None:
    policy = {"dialect": dialect, "tables": ["t"], "max_rows": 1000}
    result = check("(SELECT name FROM t) ORDER BY name DESC LIMIT 1", **policy)
    assert shop.execute(result.sql).fetchall() == [("c",)]
    result = check("(SELECT name FROM t UNION SELECT 'z') ORDER BY 1 DESC LIMIT 2", **policy)
    assert shop.execute(result.sql).fetchall() == [("z",), ("c",)]
    result = check("((SELECT name FROM t WHERE b = 2))", **policy)
    assert shop.execute(result.sql).fetchall() == [("c",)]
    assert not check("(SELECT name FROM t) ORDER BY (SELECT MAX(x) FROM other)", **policy).ok


def test_a_filtered_table_can_be_named_with_its_schema(shop: Any) -> None:
    policy = {
        "dialect": "sqlite", "tables": ["t"], "default_schema": "main",
        "row_filters": {"t": "b = {b}"},
    }  # fmt: skip
    for sql in (
        "SELECT main.t.name FROM main.t WHERE main.t.name > 'a'",
        "SELECT main.t.name FROM t WHERE EXISTS (SELECT 1 WHERE main.t.name = 'b')",
    ):
        result = check(sql, {"b": 1}, **policy)
        assert shop.execute(result.sql).fetchall() == [("b",)]


def test_duckdb_does_not_open_files() -> None:
    for name in ("'secret.csv'", '"/etc/passwd"', "secret.parquet", "'s3://bucket/x'"):
        assert not check(f"SELECT * FROM {name}", dialect="duckdb").ok
    assert check("SELECT * FROM main.orders", dialect="duckdb").ok
