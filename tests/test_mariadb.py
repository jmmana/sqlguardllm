"""MariaDB: everything MySQL's cases ask for, and what MariaDB reads differently."""

from __future__ import annotations

import logging
import os
from typing import Any

import pytest

import test_corpus as corpus
from conftest import CONTEXT
from sqlguardllm import Guard, Policy, ViolationCode

URL = os.environ.get("SQLGUARD_MARIADB_URL")
MYSQL_CASES = [case for case in corpus.load_cases() if case.get("dialect") == "mysql"]


def check(sql: str) -> Any:
    policy = Policy(
        dialect="mariadb",
        tables={"t"},
        hidden_columns={"t.x"},
        row_filters={"t": "b = 1"},
        max_rows=10,
    )
    return Guard(policy).check(sql)


@pytest.mark.parametrize("case", MYSQL_CASES, ids=lambda case: case["id"])
def test_the_mysql_cases_hold_on_mariadb(case: dict[str, Any]) -> None:
    corpus.test_case({**case, "dialect": "mariadb"})


@pytest.mark.parametrize("dialect", ["mysql", "mariadb"])
@pytest.mark.parametrize("opening", ["/*M!", "/*M!100100", "/*!", "/*!50000"])
def test_an_executable_comment_never_reaches_the_server(dialect: str, opening: str) -> None:
    """MariaDB runs what is inside ``/*M! */``; with a space after ``/*`` it is a comment."""
    guard = Guard(Policy(dialect=dialect, tables={"t"}, hidden_columns={"t.x"}))
    result = guard.check(f"SELECT a {opening} , x */ FROM t", CONTEXT)
    assert result.sql is None or ("/*M" not in result.sql and "/*!" not in result.sql)


@pytest.mark.parametrize(
    "call",
    [
        "NEXTVAL(s)", "SETVAL(s, 9)", "LASTVAL(s)", "KDF('a', 'b', 100000)",
        "MASTER_GTID_WAIT('0-1-1')", "SPIDER_DIRECT_SQL('a', 'b', 'c')", "MROONGA_COMMAND('x')",
        "SLEEP(5)", "BENCHMARK(9, 1)", "LOAD_FILE('/etc/passwd')", "GET_LOCK('a', 9)",
    ],
)  # fmt: skip
def test_denied_functions(call: str) -> None:
    assert check(f"SELECT {call} FROM t").codes == {ViolationCode.DENIED_FUNCTION}


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT a FROM t FOR SYSTEM_TIME ALL",
        "SELECT a FROM t FOR SYSTEM_TIME AS OF '2020-01-01'",
        "SELECT NEXT VALUE FOR s",
    ],
)
def test_refused_syntax(sql: str) -> None:
    assert not check(sql).ok


SYNTAX = [
    ("SELECT a FROM t WHERE c RLIKE 'o'", "c REGEXP 'o'"),
    ("SELECT a FROM t WHERE NOT c REGEXP 'z'", "c REGEXP 'z'"),
    ("SELECT j->>'$.k' FROM t", "JSON_UNQUOTE(JSON_EXTRACT(j, '$.k'))"),
    ("SELECT j->'$.k' FROM t", "JSON_EXTRACT(j, '$.k')"),
]


@pytest.mark.parametrize(("sql", "fragment"), SYNTAX)
def test_sql_that_mariadb_understands(sql: str, fragment: str) -> None:
    result = check(sql)
    assert result.ok, result.messages
    assert fragment in result.sql


@pytest.mark.parametrize("policy_dialect", ["mysql", "mariadb"])
def test_no_warning_for_a_policy_of_either_name(
    policy_dialect: str, caplog: pytest.LogCaptureFixture
) -> None:
    sa = pytest.importorskip("sqlalchemy")
    pytest.importorskip("mcp")
    pytest.importorskip("pymysql")
    from sqlguardllm.mcp_server import create_server  # noqa: PLC0415

    with caplog.at_level(logging.WARNING):
        create_server(
            Policy(dialect=policy_dialect, tables={"t"}),
            sa.create_engine("mariadb+pymysql://nobody@127.0.0.1:1/none"),
        )
    assert "the policy generates" not in caplog.text


@pytest.mark.skipif(not URL, reason="SQLGUARD_MARIADB_URL not set")
def test_the_rewritten_sql_runs_on_mariadb() -> None:
    sa = pytest.importorskip("sqlalchemy")
    engine = sa.create_engine(URL)
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE OR REPLACE TABLE t (a INT, b INT, x INT, c TEXT, j JSON)")
        conn.exec_driver_sql(
            "INSERT INTO t VALUES (1, 1, 99, 'one', '{\"k\": \"v\"}'), (2, 2, 98, 'two', '{}')"
        )
    try:
        with engine.connect() as conn:
            for sql, _ in SYNTAX:
                assert len(conn.exec_driver_sql(check(sql).sql).fetchall()) == 1, sql
            raw = "SELECT a /*M! , x */ FROM t"
            assert len(conn.exec_driver_sql(raw).fetchone()) == 2  # the server runs the comment
            assert len(conn.exec_driver_sql(check(raw).sql).fetchone()) == 1
    finally:
        with engine.begin() as conn:
            conn.exec_driver_sql("DROP TABLE t")
        engine.dispose()
