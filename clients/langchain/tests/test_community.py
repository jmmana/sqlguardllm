from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("langchain_community")
pytest.importorskip("sqlalchemy")

from sqlguardllm import Guard, Policy

from langchain_sqlguardllm import GuardedSQLDatabase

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
def uri(tmp_path: Path) -> str:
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
    return f"sqlite:///{path}"


def make_db(uri: str, **kwargs: Any) -> GuardedSQLDatabase:
    return GuardedSQLDatabase.from_uri(
        uri,
        guard=Guard(POLICY),
        context_fn=lambda: CONTEXT,
        include_tables=sorted(POLICY.tables or ()),
        **kwargs,
    )


def test_sample_rows_must_be_zero(uri: str) -> None:
    with pytest.raises(ValueError, match="sample_rows_in_table_info=0"):
        make_db(uri, sample_rows_in_table_info=3)


def test_run_filters_rows(uri: str) -> None:
    db = make_db(uri, sample_rows_in_table_info=0)
    out = db.run("SELECT id FROM invoices ORDER BY id")
    assert "10" in out and "11" in out
    assert "12" not in out


def test_run_no_throw_returns_error_string(uri: str) -> None:
    db = make_db(uri, sample_rows_in_table_info=0)
    out = db.run_no_throw("SELECT email FROM customers")
    assert isinstance(out, str)
    assert out.startswith("Error: ")
    assert "customers.email" in out
    assert SECRET not in out


def test_run_rejects_non_string(uri: str) -> None:
    db = make_db(uri, sample_rows_in_table_info=0)
    with pytest.raises(TypeError):
        db.run(object())
