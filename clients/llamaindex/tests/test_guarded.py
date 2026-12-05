from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy
from llama_index.core.embeddings import MockEmbedding
from llama_index.core.llms import MockLLM
from llama_index.core.query_engine import NLSQLTableQueryEngine
from sqlalchemy.engine import Engine
from sqlguardllm import Guard, Policy

from llama_index.tools.sqlguardllm import GuardedSQLDatabase, QueryRefused, SQLGuardToolSpec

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
def engine(tmp_path: Path) -> Iterator[Engine]:
    path = tmp_path / "sales.db"
    conn = sqlite3.connect(path)
    conn.executescript(
        f"""
        CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT, email TEXT);
        CREATE TABLE invoices (id INTEGER PRIMARY KEY, branch_id INTEGER, total REAL);
        CREATE TABLE secrets (id INTEGER PRIMARY KEY, v TEXT);
        INSERT INTO customers VALUES (1, 'Ana', '{SECRET}');
        INSERT INTO invoices VALUES (10, 1, 100.0), (11, 2, 250.0), (12, 3, 900.0);
        """
    )
    conn.commit()
    conn.close()
    eng = sqlalchemy.create_engine(f"sqlite:///{path}")
    yield eng
    eng.dispose()


@pytest.fixture()
def db(engine: Engine) -> GuardedSQLDatabase:
    return GuardedSQLDatabase(engine, guard=Guard(POLICY), context_fn=lambda: CONTEXT)


def test_allowed_query_only_returns_user_rows(db: GuardedSQLDatabase) -> None:
    text, meta = db.run_sql("SELECT id FROM invoices ORDER BY id")
    assert meta["result"] == [(10,), (11,)]
    assert "12" not in text


def test_executed_sql_has_row_filter_and_limit(db: GuardedSQLDatabase) -> None:
    res = db.guard.check("SELECT id FROM invoices", CONTEXT)
    assert res.sql is not None
    assert "branch_id IN (1, 2)" in res.sql and "LIMIT 100" in res.sql


def test_write_in_cte_is_refused(db: GuardedSQLDatabase, engine: Engine) -> None:
    with pytest.raises(QueryRefused, match="write_operation"):
        db.run_sql("WITH x AS (DELETE FROM invoices RETURNING id) SELECT * FROM x")
    with engine.connect() as c:
        assert c.exec_driver_sql("SELECT count(*) FROM invoices").scalar() == 3


def test_hidden_column_is_refused(db: GuardedSQLDatabase) -> None:
    with pytest.raises(QueryRefused, match="hidden_column"):
        db.run_sql("SELECT email FROM customers")


def test_unlisted_table_not_exposed(db: GuardedSQLDatabase) -> None:
    assert "secrets" not in db.get_usable_table_names()


def test_rejects_sample_rows_and_schema(engine: Engine) -> None:
    for kw in ({"sample_rows_in_table_info": 3}, {"schema": "main"}):
        with pytest.raises(ValueError):
            GuardedSQLDatabase(engine, guard=Guard(POLICY), context_fn=lambda: CONTEXT, **kw)


def test_toolspec(db: GuardedSQLDatabase) -> None:
    spec = SQLGuardToolSpec(db)
    assert [t.metadata.name for t in spec.to_tool_list()] == [
        "run_sql",
        "list_tables",
        "describe_table",
    ]
    assert spec.list_tables() == "customers, invoices"
    info = spec.describe_table("customers")
    assert "name" in info and "email" not in info
    assert spec.describe_table("secrets").startswith("Error")
    assert "hidden_column" in spec.run_sql("SELECT email FROM customers")
    assert "not_a_query" in spec.run_sql("DELETE FROM invoices")
    assert "10" in spec.run_sql("SELECT id FROM invoices")


def test_nl_sql_engine_with_fake_llm(db: GuardedSQLDatabase) -> None:
    class FakeLLM(MockLLM):
        def complete(self, prompt: str, formatted: bool = False, **kwargs: Any) -> Any:
            out = super().complete(prompt, formatted=formatted, **kwargs)
            out.text = "SQLQuery: SELECT email FROM customers"
            return out

    engine = NLSQLTableQueryEngine(
        sql_database=db,
        tables=["customers", "invoices"],
        llm=FakeLLM(),
        embed_model=MockEmbedding(embed_dim=8),
        synthesize_response=False,
    )
    resp = engine.query("emails?")
    assert SECRET not in str(resp.response)
    assert "hidden_column" in str(resp.response)


def test_insert_into_table_is_refused(db: GuardedSQLDatabase, engine: Engine) -> None:
    with engine.connect() as conn:
        before = conn.execute(sqlalchemy.text("SELECT COUNT(*) FROM invoices")).scalar()
    with pytest.raises(PermissionError):
        db.insert_into_table("invoices", {"id": 999, "branch_id": 1, "total": 1.0})
    with engine.connect() as conn:
        assert conn.execute(sqlalchemy.text("SELECT COUNT(*) FROM invoices")).scalar() == before
