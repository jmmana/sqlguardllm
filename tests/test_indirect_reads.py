"""Row sources that are not tables, and columns read through a star, a path or a position."""

from __future__ import annotations

from typing import Any

import duckdb
import pytest

from sqlguardllm import Guard, Policy, ViolationCode
from sqlguardllm.rules.taint import reads_untrusted


def guard(dialect: str = "postgres", **overrides: Any) -> Guard:
    return Guard(Policy(**{"dialect": dialect, "tables": {"t", "u"}, **overrides}))


INDIRECT = [
    ("postgres", "SELECT to_jsonb(t.*) FROM t"),
    ("postgres", "SELECT (x.*)::text FROM t AS x"),
    ("postgres", "SELECT (x.*).ssn FROM t AS x"),
    ("postgres", "SELECT (SELECT MAX((x.*)::text)) FROM t AS x"),
    ("postgres", "SELECT x.b FROM t AS x(a, b)"),
    ("trino", "SELECT b FROM t AS x(a, b)"),
    ("snowflake", "SELECT OBJECT_CONSTRUCT(x.*) FROM t AS x"),
    ("snowflake", "SELECT $2 FROM t"),
    ("databricks", "SELECT to_json(struct(*)) FROM t"),
    ("databricks", "SELECT x.ssn.part FROM t AS x"),
    ("databricks", "SELECT c FROM t LATERAL VIEW explode(ssn.parts) v AS c"),
    ("bigquery", "SELECT x.ssn.part FROM t AS x"),
    ("bigquery", "SELECT x.ssn.a.b.c.d FROM t AS x"),
    ("bigquery", "SELECT p FROM t AS x, UNNEST(x.ssn.parts) AS p"),
    ("duckdb", "SELECT ssn.part FROM t AS ssn"),
    ("duckdb", "SELECT ssn.part FROM t, (SELECT 1 AS n) AS ssn"),
    ("duckdb", "SELECT #2 FROM t"),
    ("tsql", "SELECT ssn.value('.', 'varchar(20)') FROM t"),
    ("tsql", "SELECT n.v.value('.', 'varchar(20)') FROM t CROSS APPLY t.ssn.nodes('/a') n(v)"),
    ("tsql", "SELECT $ROWGUID FROM t"),
]


@pytest.mark.parametrize(("dialect", "sql"), INDIRECT)
def test_a_hidden_or_masked_column_is_not_reached_indirectly(dialect: str, sql: str) -> None:
    hidden = guard(dialect, hidden_columns={"t.ssn"}).check(sql)
    assert hidden.codes == {ViolationCode.HIDDEN_COLUMN}
    masked = guard(dialect, masked_columns={"t.ssn": "redact"}).check(sql)
    assert masked.codes == {ViolationCode.HIDDEN_COLUMN}


@pytest.mark.parametrize(("dialect", "sql"), INDIRECT)
def test_the_same_query_passes_when_nothing_is_protected(dialect: str, sql: str) -> None:
    assert guard(dialect).check(sql).ok
    assert guard(dialect, hidden_columns={"u.ssn"}).check(sql).ok


@pytest.mark.parametrize(
    ("dialect", "sql"),
    [
        ("postgres", "SELECT COUNT(*), COUNT(x.*) FROM t AS x"),
        ("postgres", "SELECT COUNT(*) FILTER (WHERE x.id > 1) FROM t AS x"),
        ("bigquery", "SELECT x.address.city FROM t AS x"),
        ("bigquery", "SELECT x.info.ssn FROM t AS x"),  # a field that shares the name
        ("bigquery", "SELECT ds.t.id FROM ds.t"),
        ("duckdb", "SELECT t.id FROM t"),
        ("oracle", "SELECT pkg.total(x.id) FROM t x"),
        ("tsql", "SELECT dbo.total(x.id) FROM t AS x"),
        ("snowflake", "SELECT s.$1 FROM (SELECT id FROM t) AS s"),
    ],
)
def test_ordinary_reads_next_to_a_hidden_column_pass(dialect: str, sql: str) -> None:
    result = guard(dialect, tables={"t", "ds.t"}, hidden_columns={"t.ssn", "ds.t.ssn"}).check(sql)
    assert result.ok, result.messages


def test_a_table_named_like_its_hidden_column() -> None:
    sql = "SELECT ssn.id FROM ssn"
    values: dict[str, Any] = {"tables": {"ssn"}, "hidden_columns": {"ssn.ssn"}}
    assert guard("bigquery", **values).check(sql).ok
    # DuckDB would read field `id` of the column if the table had no column `id`.
    assert not guard("duckdb", **values).check(sql).ok
    assert guard("duckdb", **values, schema={"ssn": ["id", "ssn"]}).check(sql).ok


def test_every_way_duckdb_reads_the_column_is_refused() -> None:
    connection = duckdb.connect()
    connection.execute("CREATE TABLE t (id INT, ssn STRUCT(part VARCHAR))")
    connection.execute("INSERT INTO t VALUES (1, {'part': 'LEAKED'})")
    checker = guard("duckdb", hidden_columns={"t.ssn"})
    for sql in (
        "SELECT x.ssn.part FROM t AS x",
        "SELECT ssn.part FROM t AS ssn",
        "SELECT ssn.part FROM t, (SELECT 1 AS n) AS ssn",
        "SELECT #2 FROM t",
        "SELECT * LIKE 'ss%' FROM t",
        "SELECT to_json(x) FROM t AS x",
    ):
        assert "LEAKED" in str(connection.execute(sql).fetchall()), sql
        assert not checker.check(sql).ok, sql


@pytest.mark.parametrize(
    ("dialect", "sql", "expected"),
    [
        ("postgres", "SELECT to_jsonb(x.*) FROM t AS x", {"*"}),
        ("postgres", "SELECT x.b FROM t AS x(a, b)", {"*", "b"}),
        ("postgres", "SELECT COUNT(*) FROM t", set()),
        ("bigquery", "SELECT x.body.text FROM t AS x", {"body"}),
        ("bigquery", "SELECT body.text FROM t", {"body"}),
        ("tsql", "SELECT x.body.value('.', 'int') FROM t AS x", {"body"}),
        ("tsql", "SELECT dbo.total(x.id) FROM t AS x", {"id"}),
        ("duckdb", "SELECT #2 FROM t", {"*"}),
    ],
)
def test_explain_and_taint_see_indirect_reads(dialect: str, sql: str, expected: set[str]) -> None:
    checker = guard(dialect, untrusted_columns={"t.body"}, sensitive_tables={"u"})
    explanation = checker.explain(sql)
    assert explanation.columns == {"t": frozenset(expected)}
    tainted = reads_untrusted(explanation, checker._compiled, sql)
    assert bool(tainted) is bool(expected & {"*", "body"})


@pytest.mark.parametrize(
    ("dialect", "source"),
    [
        ("postgres", "CROSS JOIN LATERAL f(t.id) x"),
        ("postgres", "LEFT JOIN LATERAL public.f(t.id) AS x(a) ON TRUE"),
        ("redshift", "CROSS JOIN LATERAL f(t.id) x"),
        ("tsql", "CROSS APPLY dbo.f(t.id) x"),
        ("tsql", "OUTER APPLY f(t.id) x"),
        ("tsql", "CROSS APPLY dbo.nodes(1) x"),
        ("oracle", "CROSS APPLY TABLE(f(t.id)) x"),
        ("snowflake", ", TABLE(f(t.id)) x"),
        ("snowflake", ", TABLE(INFORMATION_SCHEMA.QUERY_HISTORY()) x"),
        ("databricks", "LATERAL VIEW f(t.id) x AS a"),
        ("databricks", ", LATERAL read_files('s3://bucket') x"),
        ("duckdb", ", LATERAL f(t.id) x"),
    ],
)
def test_a_function_is_not_a_way_around_the_table_allowlist(dialect: str, source: str) -> None:
    sql = f"SELECT x.* FROM t {source}"
    assert ViolationCode.TABLE_NOT_ALLOWED in guard(dialect).check(sql).codes


@pytest.mark.parametrize(
    ("dialect", "source"),
    [
        ("postgres", "CROSS JOIN LATERAL jsonb_each_text(t.doc) x"),
        ("postgres", "CROSS JOIN LATERAL pg_catalog.jsonb_each(t.doc) x"),
        ("postgres", "CROSS JOIN LATERAL generate_series(1, t.n) WITH ORDINALITY x"),
        ("postgres", "CROSS JOIN LATERAL regexp_matches(t.s, 'a', 'g') x"),
        ("tsql", "CROSS APPLY GENERATE_SERIES(1, 5) x"),
        ("oracle", "CROSS APPLY JSON_TABLE(t.doc, '$' COLUMNS (a PATH '$.a')) x"),
        ("snowflake", ", LATERAL SPLIT_TO_TABLE(t.s, ',') x"),
        ("snowflake", ", TABLE(GENERATOR(ROWCOUNT => 10)) x"),
        ("databricks", "LATERAL VIEW OUTER explode(t.tags) x AS a"),
        ("databricks", "LATERAL VIEW posexplode(t.tags) x AS p, a"),
        ("databricks", "LATERAL VIEW json_tuple(t.doc, 'a') x AS a"),
        ("duckdb", ", LATERAL unnest(t.tags) x"),
        ("trino", "CROSS JOIN UNNEST(t.tags) AS x(a)"),
    ],
)
def test_functions_that_only_spread_their_arguments_pass(dialect: str, source: str) -> None:
    result = guard(dialect).check(f"SELECT t.id FROM t {source}")
    assert result.ok, result.messages


def test_the_arguments_of_a_safe_function_are_still_checked() -> None:
    sql = "SELECT x.value FROM t, LATERAL FLATTEN(input => (SELECT ARRAY_AGG(ssn) FROM users)) x"
    assert guard("snowflake").check(sql).codes == {ViolationCode.TABLE_NOT_ALLOWED}


def test_allowlist_mode_can_name_a_table_function() -> None:
    sql = "SELECT x.a FROM t CROSS JOIN LATERAL f(t.id) x"
    named = guard(function_policy="allowlist", allowed_functions={"f"})
    assert named.check(sql).ok
    other = guard(function_policy="allowlist", allowed_functions={"g"})
    assert not other.check(sql).ok


def test_a_renaming_alias_does_not_satisfy_a_required_filter() -> None:
    checker = guard(required_filters={"t": ["tenant_id"]})
    assert checker.check("SELECT x.id FROM t AS x WHERE x.tenant_id = 1").ok
    result = checker.check("SELECT x.b FROM t AS x(tenant_id, b) WHERE x.tenant_id = 1")
    assert result.codes == {ViolationCode.MISSING_REQUIRED_FILTER}


def test_a_lock_hint_without_with_is_refused() -> None:
    # Which code it gets depends on the sqlglot version: older ones read a function `t(XLOCK)`.
    assert not guard("tsql").check("SELECT id FROM t (XLOCK)").ok


def test_rows_from_is_refused_without_an_exception() -> None:
    result = guard().check("SELECT * FROM ROWS FROM (f(1), g(2)) x")
    assert result.codes == {ViolationCode.TABLE_NOT_ALLOWED}
