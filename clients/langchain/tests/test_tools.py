from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("langchain_core")
sqlalchemy = pytest.importorskip("sqlalchemy")

from sqlalchemy.engine import Engine
from sqlguardllm import Guard, Policy

from langchain_sqlguardllm import sql_query_tool, sqlalchemy_executor

POLICY = Policy(
    dialect="sqlite",
    tables={"customers", "invoices"},
    hidden_columns={"customers.email"},
    row_filters={"invoices": "branch_id IN ({user.branches})"},
    max_rows=100,
)
CONTEXT: dict[str, Any] = {"user": {"branches": [1, 2]}}
SECRET = "ana@example.com"


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "sales.db"
    conn = sqlite3.connect(path)
    conn.executescript(
        f"""
        CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT, email TEXT);
        CREATE TABLE invoices (id INTEGER PRIMARY KEY, branch_id INTEGER, total REAL);
        INSERT INTO customers VALUES (1, 'Ana', '{SECRET}');
        INSERT INTO invoices VALUES (10, 1, 100.0), (11, 2, 250.0), (12, 3, 900.0);
        """
    )
    conn.commit()
    conn.close()
    return path


@pytest.fixture()
def engine(db_path: Path) -> Iterator[Engine]:
    eng = sqlalchemy.create_engine(f"sqlite:///{db_path}")
    yield eng
    eng.dispose()


def test_allowed_query_returns_only_user_rows(engine: Engine) -> None:
    tool = sql_query_tool(Guard(POLICY), sqlalchemy_executor(engine), lambda: CONTEXT)
    out = tool.invoke({"query": "SELECT id FROM invoices ORDER BY id"})
    assert "10" in out and "11" in out
    assert "12" not in out


def test_hidden_column_is_error_string(engine: Engine) -> None:
    tool = sql_query_tool(Guard(POLICY), sqlalchemy_executor(engine), lambda: CONTEXT)
    out = tool.invoke({"query": "SELECT email FROM customers"})
    assert out.startswith("Error: ")
    assert "customers.email" in out
    assert SECRET not in out


def test_write_is_error_string(engine: Engine) -> None:
    tool = sql_query_tool(Guard(POLICY), sqlalchemy_executor(engine), lambda: CONTEXT)
    out = tool.invoke({"query": "DELETE FROM invoices"})
    assert out.startswith("Error: ")
    assert "write" in out.lower() or "read" in out.lower() or "select" in out.lower()


def test_execute_failure_is_generic(engine: Engine) -> None:
    def boom(sql: str) -> list[tuple[Any, ...]]:
        raise RuntimeError("secret-internal-detail /var/db/path")

    tool = sql_query_tool(Guard(POLICY), boom, lambda: CONTEXT)
    out = tool.invoke({"query": "SELECT id FROM invoices"})
    assert out.startswith("Error")
    assert "secret-internal-detail" not in out
    assert "/var/db/path" not in out


def test_custom_name_and_description(engine: Engine) -> None:
    tool = sql_query_tool(
        Guard(POLICY),
        sqlalchemy_executor(engine),
        lambda: CONTEXT,
        name="run_sql",
        description="Run SQL.",
    )
    assert tool.name == "run_sql"
    assert tool.description == "Run SQL."


def test_sqlalchemy_executor_never_commits(engine: Engine, db_path: Path) -> None:
    execute = sqlalchemy_executor(engine)
    execute("INSERT INTO invoices VALUES (99, 1, 1.0)")
    execute("DELETE FROM invoices")
    conn = sqlite3.connect(db_path)
    try:
        assert conn.execute("SELECT COUNT(*) FROM invoices").fetchone() == (3,)
    finally:
        conn.close()
