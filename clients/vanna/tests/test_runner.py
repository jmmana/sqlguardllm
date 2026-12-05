from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("vanna")

from sqlguardllm import Guard, Policy
from vanna import ToolCall, ToolContext, ToolRegistry, User
from vanna.capabilities.sql_runner import RunSqlToolArgs, SqlRunner
from vanna.integrations.local import LocalFileSystem
from vanna.integrations.local.agent_memory import DemoAgentMemory
from vanna.integrations.sqlite import SqliteRunner

from vanna_sqlguardllm import GuardedSqlRunner, SqlGuardRefusal, guarded_run_sql_tool

POLICY = Policy(
    dialect="sqlite",
    tables={"customers", "invoices"},
    hidden_columns={"customers.email"},
    row_filters={"invoices": "branch_id IN ({user.branches})"},
    max_rows=100,
)
SECRET = "ana@example.com"


class Recorder(SqlRunner):
    """Wraps a runner and remembers the SQL it was asked to run."""

    def __init__(self, inner: SqlRunner) -> None:
        self.inner = inner
        self.seen: list[str] = []

    async def run_sql(self, args: RunSqlToolArgs, context: ToolContext) -> Any:
        self.seen.append(args.sql)
        return await self.inner.run_sql(args, context)


def make_context() -> ToolContext:
    user = User(id="ana", group_memberships=["user"], metadata={"branches": [1, 2]})
    return ToolContext(
        user=user, conversation_id="c", request_id="r", agent_memory=DemoAgentMemory()
    )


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
def recorder(db_path: Path) -> Recorder:
    return Recorder(SqliteRunner(database_path=str(db_path)))


def call_tool(recorder: Recorder, tmp_path: Path, sql: str) -> Any:
    tool = guarded_run_sql_tool(
        recorder, Guard(POLICY), file_system=LocalFileSystem(str(tmp_path / "out"))
    )
    registry = ToolRegistry()
    registry.register_local_tool(tool, access_groups=["user"])
    call = ToolCall(id="1", name="run_sql", arguments={"sql": sql})
    return asyncio.run(registry.execute(call, make_context()))


def test_allowed_query_is_rewritten_with_filter_and_limit(
    recorder: Recorder, tmp_path: Path
) -> None:
    result = call_tool(recorder, tmp_path, "SELECT id FROM invoices ORDER BY id")
    assert result.success
    assert "10" in result.result_for_llm and "11" in result.result_for_llm
    assert "12" not in result.result_for_llm
    (executed,) = recorder.seen
    assert "branch_id IN (1, 2)" in executed
    assert "LIMIT 100" in executed.upper()


def test_write_hidden_in_cte_is_refused(recorder: Recorder, tmp_path: Path) -> None:
    sql = "WITH gone AS (DELETE FROM invoices RETURNING id) SELECT id FROM gone"
    result = call_tool(recorder, tmp_path, sql)
    assert not result.success
    assert "write_operation" in result.result_for_llm
    assert recorder.seen == []


def test_hidden_column_is_refused_and_message_reaches_the_agent(
    recorder: Recorder, tmp_path: Path
) -> None:
    result = call_tool(recorder, tmp_path, "SELECT name, email FROM customers")
    assert not result.success
    assert result.result_for_llm.startswith("Error executing query: Refused by the SQL firewall")
    assert "hidden_column" in result.result_for_llm
    assert "customers.email is a hidden column" in result.result_for_llm
    assert "Rewrite the query" in result.result_for_llm
    assert SECRET not in result.result_for_llm
    assert recorder.seen == []


def test_runner_raises_refusal_with_codes(recorder: Recorder) -> None:
    runner = GuardedSqlRunner(recorder, Guard(POLICY))
    with pytest.raises(SqlGuardRefusal) as info:
        asyncio.run(runner.run_sql(RunSqlToolArgs(sql="DROP TABLE invoices"), make_context()))
    assert info.value.codes
    assert recorder.seen == []
