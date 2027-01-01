"""#375: a bare name equal to its table is a column, not a whole row, where the dialect has none."""

from __future__ import annotations

import sqlite3
from types import SimpleNamespace
from typing import Any

import pytest

from sqlguardllm import Guard, Policy
from sqlguardllm.rules._whole_row import NO_WHOLE_ROW_DIALECTS, may_be_whole_row
from sqlguardllm.rules.taint import reads_untrusted

CONTEXT = {"user": {"tenant_id": 7}}
FILTER = {"t": "tenant_id = :tenant"}


def policy(dialect: str = "sqlite", **overrides: Any) -> Policy:
    values: dict[str, Any] = {
        "dialect": dialect,
        "tables": {"t"},
        "hidden_columns": {"t._secret"},
    }
    values.update(overrides)
    return Policy(**values)


def check(sql: str, dialect: str = "sqlite", **overrides: Any) -> Any:
    return Guard(policy(dialect, **overrides)).check(sql)


def details(result: Any) -> list[str]:
    return [v.detail for v in result.violations]


def explanation(columns: dict[str, set[str]], sql: str) -> Any:
    return SimpleNamespace(
        tables=frozenset({"t"}),
        columns={k: frozenset(v) for k, v in columns.items()},
        unresolved_columns=frozenset(),
        sql=sql,
    )


# 1-2: the reported cases -------------------------------------------------------------------


def test_reported_case_is_accepted_and_is_the_column_on_a_real_engine() -> None:
    result = check("SELECT t FROM t")
    assert result.ok, details(result)
    conn = sqlite3.connect(":memory:")
    conn.executescript(
        "CREATE TABLE t(t TEXT, _secret TEXT, tenant_id INT); INSERT INTO t VALUES ('a','s',7);"
    )
    assert conn.execute(result.sql).fetchall() == [("a",)]


def test_spider_example_is_accepted() -> None:
    sql = (
        "SELECT Aircraft FROM aircraft "
        "WHERE Aircraft_ID NOT IN (SELECT Winning_Aircraft FROM MATCH)"
    )
    result = check(sql, tables={"aircraft", "match"}, hidden_columns={"aircraft._secret"})
    assert result.ok, details(result)


# 3: the hidden column is still refused in the analogous queries ----------------------------


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT _secret FROM t",
        "SELECT x._secret FROM t AS x",
        "SELECT a FROM (SELECT _secret AS a FROM t) AS s",
        "SELECT t FROM t WHERE EXISTS (SELECT 1 FROM t AS u WHERE u._secret = t._secret)",
        "WITH c AS (SELECT _secret FROM t) SELECT * FROM c",
        "SELECT t FROM t UNION SELECT _secret FROM t",
        "SELECT * FROM t",
        "SELECT t FROM t JOIN t AS u USING (_secret)",
        "SELECT t FROM t NATURAL JOIN t AS u",
    ],
)
def test_hidden_column_is_still_refused_on_sqlite(sql: str) -> None:
    result = check(sql)
    assert not result.ok
    assert result.violations


# 4-5: the name itself is hidden or masked --------------------------------------------------


def test_hidden_column_named_like_its_table_is_refused() -> None:
    result = check("SELECT t FROM t", hidden_columns={"t.t"})
    assert not result.ok
    assert any("t.t" in d for d in details(result))


def test_masked_column_named_like_its_table_is_masked_in_select_only() -> None:
    masks = {"masked_columns": {"t.t": "redact"}, "hidden_columns": set()}
    ok = check("SELECT t FROM t", **masks)
    assert ok.ok, details(ok)
    assert ok.sql is not None and "***" in ok.sql
    assert not check("SELECT 1 FROM t WHERE t = 'a'", **masks).ok
    assert not check("SELECT 1 FROM t ORDER BY t", **masks).ok


# 6: taint ----------------------------------------------------------------------------------


def test_taint_reads_the_column_not_the_row_on_sqlite() -> None:
    sql = "SELECT t FROM t"
    on_t = Guard(policy(untrusted_columns={"t.t"}))._compiled
    assert reads_untrusted(explanation({"t": {"t"}}, sql), on_t, sql) == {"t.t"}
    on_body = Guard(policy(untrusted_columns={"t.body"}))._compiled
    assert reads_untrusted(explanation({"t": {"t"}}, sql), on_body, sql) == set()
    pg_body = Guard(policy("postgres", untrusted_columns={"t.body"}))._compiled
    assert reads_untrusted(explanation({"t": {"t"}}, sql), pg_body, sql) == {"t.body"}


def test_taint_schema_override_needs_the_column_on_every_same_named_table() -> None:
    sql = "SELECT t FROM t"
    both = {"a.t": ["t", "body"], "b.t": ["body"]}  # only a.t has a column t
    split = Guard(policy("postgres", untrusted_columns={"t.body"}, schema=both))._compiled
    assert reads_untrusted(explanation({"t": {"t"}}, sql), split, sql) == {"t.body"}
    one = Guard(
        policy("postgres", untrusted_columns={"t.body"}, schema={"t": ["t", "body"]})
    )._compiled
    assert reads_untrusted(explanation({"t": {"t"}}, sql), one, sql) == set()


# 7: writes ---------------------------------------------------------------------------------


def write_guard(dialect: str, **overrides: Any) -> Guard:
    writes = {"tables": {"t": {"update": ["a"], "insert": False, "delete": False}}}
    return Guard(policy(dialect, writes=writes, row_filters=FILTER, **overrides))


def test_write_with_bare_table_name_column_on_sqlite_vs_postgres() -> None:
    sql = "UPDATE t SET a = 'x' WHERE t = 1"
    assert write_guard("sqlite").check_write(sql, CONTEXT).ok
    refused = write_guard("postgres").check_write(sql, CONTEXT)
    assert not refused.ok
    assert any("whole-row reference to t" in d for d in details(refused))


def test_write_still_refuses_a_hidden_column_named_like_its_table() -> None:
    result = write_guard("sqlite", hidden_columns={"t.t"}).check_write(
        "UPDATE t SET a = 'x' WHERE t = 1", CONTEXT
    )
    assert not result.ok


# 8: per dialect, with the real engine ------------------------------------------------------


@pytest.mark.parametrize(
    ("dialect", "ok"),
    [
        ("sqlite", True),
        ("postgres", False),
        ("duckdb", False),
        ("bigquery", False),
        ("tsql", False),
    ],
)
def test_only_verified_dialects_accept_the_bare_name(dialect: str, ok: bool) -> None:
    assert check("SELECT t FROM t", dialect).ok is ok


def test_allowlist_is_verified_against_the_real_engine() -> None:
    assert {"sqlite"} == NO_WHOLE_ROW_DIALECTS
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE t(t TEXT, b TEXT)")
    conn.execute("INSERT INTO t VALUES ('a', 'b')")
    assert conn.execute("SELECT t FROM t").fetchall() == [("a",)]
    with pytest.raises(sqlite3.OperationalError, match="no such column"):
        conn.execute("SELECT x FROM t AS x")
    with pytest.raises(sqlite3.OperationalError, match="no such column"):
        conn.execute("SELECT t FROM (SELECT b FROM t) AS t")


# 9: schema override ------------------------------------------------------------------------


def test_schema_listing_the_column_wins_in_every_dialect() -> None:
    schema = {"t": ["t", "_secret"]}
    assert check("SELECT t FROM t", "postgres", schema=schema).ok
    assert not check("SELECT t FROM t", "postgres").ok
    assert not check("SELECT t FROM t", "postgres", schema={"t": ["b"]}).ok
    assert not check("SELECT _secret FROM t", "postgres", schema=schema).ok


def test_alias_stays_refused_unless_the_schema_lists_the_column() -> None:
    for dialect in ("sqlite", "postgres"):
        assert not check("SELECT x FROM t AS x", dialect).ok
        assert check("SELECT x FROM t AS x", dialect, schema={"t": ["x"]}).ok


def test_alias_on_sqlite_customers_example() -> None:
    kw = {"tables": {"customers"}, "hidden_columns": {"customers.tax_id"}}
    assert not check("SELECT c FROM customers c", **kw).ok
    assert check("SELECT c FROM customers c", schema={"customers": ["c"]}, **kw).ok


# 10: the four rules agree ------------------------------------------------------------------


@pytest.mark.parametrize(
    "dialect", ["sqlite", "postgres", "duckdb", "bigquery", "mysql", "mariadb"]
)
def test_four_rules_agree_on_whole_row_versus_column(dialect: str) -> None:
    expected = may_be_whole_row("t", dialect, table="t")
    select = "SELECT t FROM t"
    hidden = check(select, dialect)
    masked = check(select, dialect, hidden_columns=set(), masked_columns={"t._secret": "redact"})
    compiled = Guard(policy(dialect, untrusted_columns={"t.body"}))._compiled
    tainted = reads_untrusted(explanation({"t": {"t"}}, select), compiled, select) != set()
    writes = write_guard(dialect).check_write("UPDATE t SET a = 'x' WHERE t = 1", CONTEXT)
    whole_row_flags = (
        not hidden.ok,
        not masked.ok,
        tainted,
        any("whole-row" in d for d in details(writes)),
    )
    assert whole_row_flags == (expected,) * 4
