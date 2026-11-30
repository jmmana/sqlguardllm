from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("langchain")
pytest.importorskip("langchain_community")
pytest.importorskip("sqlalchemy")

import sqlalchemy
from langchain.agents import create_agent
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, ToolMessage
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


class _FakeToolModel(GenericFakeChatModel):
    """The fake chat model with a no-op ``bind_tools`` so ``create_agent`` can use it."""

    def bind_tools(self, tools: Any, **kwargs: Any) -> Any:
        return self


def test_agent_gets_guarded_error_then_answers(tmp_path: Path) -> None:
    path = tmp_path / "sales.db"
    conn = sqlite3.connect(path)
    conn.executescript(
        f"""
        CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT, email TEXT);
        CREATE TABLE invoices (id INTEGER PRIMARY KEY, branch_id INTEGER, total REAL);
        INSERT INTO customers VALUES (1, 'Ana', '{SECRET}');
        INSERT INTO invoices VALUES (10, 1, 100.0);
        """
    )
    conn.commit()
    conn.close()
    engine = sqlalchemy.create_engine(f"sqlite:///{path}")
    try:
        tool = sql_query_tool(Guard(POLICY), sqlalchemy_executor(engine), lambda: CONTEXT)
        messages = iter(
            [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "sql_db_query",
                            "args": {"query": "SELECT email FROM customers"},
                            "id": "call_1",
                        }
                    ],
                ),
                AIMessage(content="I cannot read customer emails."),
            ]
        )
        model = _FakeToolModel(messages=messages)
        agent = create_agent(model, [tool])
        result = agent.invoke({"messages": [("user", "What is Ana's email?")]})
    finally:
        engine.dispose()

    tool_messages = [m for m in result["messages"] if isinstance(m, ToolMessage)]
    assert len(tool_messages) == 1
    content = str(tool_messages[0].content)
    assert content.startswith("Error: ")
    assert "customers.email" in content
    assert SECRET not in content
    final = result["messages"][-1]
    assert isinstance(final, AIMessage)
    assert final.content
