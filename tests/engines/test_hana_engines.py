"""SAP Business One style questions on a real SAP HANA, with and without the guard.

Two schemas hold the same invented company: one with every branch, one with the rows of a single
branch. Every question, guarded and run on the first, must return exactly what the plain question
returns on the second.

Runs when SQLGUARD_HANA_URL is set (``hana://user:password@host:port``) and ``hdbcli`` is
installed; ``SERVERS=hana sh benchmarks/before_after/run.sh`` starts a temporary HANA and runs it.
"""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from typing import Any
from urllib.parse import unquote, urlsplit

import pytest
from hana_business import BRANCH, BY_BRANCH, COLUMNS, QUESTIONS, rows

from sqlguardllm import Guard, Policy

URL = os.environ.get("SQLGUARD_HANA_URL")
if not URL:
    pytest.skip("SQLGUARD_HANA_URL not set", allow_module_level=True)
dbapi = pytest.importorskip("hdbcli.dbapi")

ALL, ONE = "SBO_ALL", "SBO_ONE"


@pytest.fixture(scope="module")
def cursor() -> Iterator[Any]:
    url = urlsplit(URL or "")
    connection = dbapi.connect(
        address=url.hostname,
        port=url.port,
        user=unquote(url.username or ""),
        password=unquote(url.password or ""),
    )
    cursor = connection.cursor()

    def drop() -> None:
        for schema in (ALL, ONE):
            cursor.execute("SELECT 1 FROM SYS.SCHEMAS WHERE SCHEMA_NAME = ?", (schema,))
            if cursor.fetchall():
                cursor.execute(f"DROP SCHEMA {schema} CASCADE")

    drop()
    for schema in (ALL, ONE):
        cursor.execute(f"CREATE SCHEMA {schema}")
        for table, data in rows().items():
            columns = ", ".join(f'"{name}" {kind}' for name, kind in COLUMNS[table].items())
            cursor.execute(f"CREATE COLUMN TABLE {schema}.{table} ({columns})")
            kept = [
                row for row in data if schema == ALL or table not in BY_BRANCH or row[-1] == BRANCH
            ]
            marks = ", ".join("?" * len(COLUMNS[table]))
            cursor.executemany(f"INSERT INTO {schema}.{table} VALUES ({marks})", kept)
    yield cursor
    drop()
    connection.close()


@pytest.fixture(scope="module")
def guard() -> Guard:
    return Guard(
        Policy(
            dialect="hana",
            tables=[f'"{table}"' for table in COLUMNS],
            row_filters={f'"{table}"': '"BPLId" = {branch}' for table in BY_BRANCH},
            default_schema=ALL,
            max_rows=100_000,
        )
    )


def run(cursor: Any, schema: str, sql: str) -> list[tuple[Any, ...]]:
    cursor.execute(f"SET SCHEMA {schema}")
    cursor.execute(sql)
    return [tuple(row) for row in cursor.fetchall()]


@pytest.mark.parametrize("question", QUESTIONS)
def test_the_answer_is_the_one_of_the_branch(cursor: Any, guard: Guard, question: str) -> None:
    result = guard.check(question, {"branch": BRANCH})
    assert result.ok and result.sql, result.messages
    guarded = run(cursor, ALL, result.sql)
    expected = run(cursor, ONE, question.rstrip(";").replace(ALL, ONE))
    if "ORDER BY" not in question:
        guarded, expected = sorted(guarded, key=str), sorted(expected, key=str)
    assert guarded == expected


def test_the_query_timeout_is_in_seconds(cursor: Any) -> None:
    """``mcp_server`` sets it with ``setquerytimeout``, whose unit SAP does not document."""
    slow = (
        "SELECT COUNT(*) FROM SERIES_GENERATE_INTEGER(1, 0, {rows}) AS a "
        "CROSS JOIN SERIES_GENERATE_INTEGER(1, 0, 2000) AS b "
        "WHERE MOD(a.GENERATED_PERIOD_START * b.GENERATED_PERIOD_START, 7) = 3"
    )
    rows, seconds = 1_000, 0.0
    while seconds < 0.2 and rows < 10_000_000:  # long enough to tell 60 ms from 60 s
        rows *= 4
        start = time.monotonic()
        cursor.execute(slow.format(rows=rows))
        cursor.fetchall()
        seconds = time.monotonic() - start
    assert seconds >= 0.2
    cursor.setquerytimeout(60)
    cursor.execute(slow.format(rows=rows))
    assert cursor.fetchall()
    cursor.setquerytimeout(0)
