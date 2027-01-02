"""The guard as middleware of a real FastMCP server, called by its own client."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastmcp")

from fastmcp import Client, FastMCP
from fastmcp.exceptions import ToolError

from sqlguardllm import Guard, Policy
from sqlguardllm.fastmcp import SqlGuardMiddleware, setup_middleware
from sqlguardllm.proxy import ProxyConfigError

POLICY = {
    "dialect": "sqlite",
    "tables": ["invoices"],
    "hidden_columns": ["invoices.secret"],
    "row_filters": {"invoices": "company IN ({company})"},
}


def _server() -> tuple[FastMCP, list[str]]:
    """A server without any protection, and the queries that reach it."""
    mcp: FastMCP = FastMCP("unsafe")
    seen: list[str] = []
    db = sqlite3.connect(":memory:", check_same_thread=False)
    db.executescript(
        "CREATE TABLE invoices (id, company, total, secret);"
        "INSERT INTO invoices VALUES (1, 1, 10, 'a'), (2, 2, 20, 'b');"
    )

    @mcp.tool
    def run_query(query: str, limit: int = 5) -> list[list[Any]]:
        seen.append(query)
        if "total = 99" in query:
            raise ValueError('invalid input syntax for type integer: "Ann"')
        return [list(row) for row in db.execute(query).fetchmany(limit)]

    @mcp.tool
    def version() -> str:
        return "1"

    @mcp.tool
    def explain(sql: str = "") -> str:
        seen.append(sql)
        return "plan"

    @mcp.tool
    def drop_everything() -> str:
        seen.append("drop")
        return "done"

    @mcp.resource("data://invoices")
    def invoices() -> str:
        return "secret rows"

    @mcp.prompt
    def ask() -> str:
        return "hello"

    return mcp, seen


def _ask(mcp: FastMCP, action: Callable[[Any], Any]) -> Any:
    async def run() -> Any:
        async with Client(mcp) as client:
            return await action(client)

    return asyncio.run(run())


def _guarded(**options: Any) -> tuple[FastMCP, list[str]]:
    mcp, seen = _server()
    options.setdefault("context", {"company": 1})
    guard = Guard(Policy.from_dict(POLICY))
    mcp.add_middleware(SqlGuardMiddleware(guard, {"run_query": "query"}, **options))
    return mcp, seen


def _query(mcp: FastMCP, sql: str) -> Any:
    return _ask(mcp, lambda c: c.call_tool("run_query", {"query": sql, "limit": 3})).data


def test_the_server_only_gets_the_rewritten_query() -> None:
    mcp, seen = _guarded()
    assert _query(mcp, "SELECT id, total FROM invoices") == [[1, 10]]
    assert len(seen) == 1 and "company IN (1)" in seen[0]


@pytest.mark.parametrize(
    ("sql", "code"),
    [
        ("DELETE FROM invoices", "not_a_query"),
        ("SELECT secret FROM invoices", "hidden_column"),
        ("SELECT * FROM sqlite_master", "table_not_allowed"),
    ],
)
def test_what_the_policy_refuses_never_reaches_the_server(sql: str, code: str) -> None:
    mcp, seen = _guarded()
    with pytest.raises(ToolError, match=code):
        _query(mcp, sql)
    assert seen == []


def test_only_the_named_tools_exist() -> None:
    mcp, seen = _guarded(allow=["version"])
    assert {t.name for t in _ask(mcp, lambda c: c.list_tools())} == {"run_query", "version"}
    assert _ask(mcp, lambda c: c.call_tool("version", {})).data == "1"
    with pytest.raises(ToolError, match="tool_not_allowed"):
        _ask(mcp, lambda c: c.call_tool("drop_everything", {}))
    assert seen == []


def test_an_allowed_tool_cannot_carry_sql() -> None:
    mcp, seen = _guarded(allow=["explain"])
    with pytest.raises(ToolError, match="tool_not_allowed"):
        _ask(mcp, lambda c: c.call_tool("explain", {"sql": "SELECT secret FROM invoices"}))
    assert seen == []


def test_resources_and_prompts_are_closed() -> None:
    mcp, _ = _guarded()
    assert _ask(mcp, lambda c: c.list_resources()) == []
    assert _ask(mcp, lambda c: c.list_prompts()) == []
    with pytest.raises(Exception, match=r"(?i)not.allowed|not available|not found"):
        _ask(mcp, lambda c: c.read_resource("data://invoices"))
    with pytest.raises(Exception, match=r"(?i)not.allowed|not available|unknown prompt"):
        _ask(mcp, lambda c: c.get_prompt("ask"))


def test_the_context_can_change_on_each_call() -> None:
    companies = iter([1, 2])
    mcp, _ = _guarded(context=lambda: {"company": next(companies)})
    assert _query(mcp, "SELECT id FROM invoices") == [[1]]
    assert _query(mcp, "SELECT id FROM invoices") == [[2]]


def test_it_is_closed_without_context_or_if_it_fails() -> None:
    mcp, seen = _guarded(context=None)
    with pytest.raises(ToolError, match="missing_context"):
        _query(mcp, "SELECT id FROM invoices")
    mcp, more = _guarded(context=lambda: {}["user"])
    with pytest.raises(ToolError, match="guard_error"):
        _query(mcp, "SELECT id FROM invoices")
    assert seen == more == []


def test_errors_do_not_carry_data() -> None:
    mcp, _ = _guarded()
    with pytest.raises(ToolError) as caught:
        _query(mcp, "SELECT id FROM invoices WHERE total = 99")
    assert "invalid input syntax" in str(caught.value) and "Ann" not in str(caught.value)


def test_from_the_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    policy, names = tmp_path / "policy.json", tmp_path / "map.json"
    policy.write_text(json.dumps(POLICY))
    names.write_text(
        json.dumps({"dialect": "sqlite", "sql_tools": {"run_query": {"sql_arg": "query"}}})
    )
    mcp, _ = _server()
    monkeypatch.delenv("SQLGUARD_POLICY", raising=False)
    with pytest.raises(ProxyConfigError, match="SQLGUARD_POLICY"):
        setup_middleware(mcp)
    monkeypatch.setenv("SQLGUARD_POLICY", str(policy))
    monkeypatch.setenv("SQLGUARD_MAP", str(names))
    monkeypatch.setenv("SQLGUARD_CONTEXT", "[1]")
    with pytest.raises(ProxyConfigError, match="SQLGUARD_CONTEXT"):
        setup_middleware(mcp)
    monkeypatch.setenv("SQLGUARD_CONTEXT", '{"company": 2}')
    setup_middleware(mcp)
    assert _query(mcp, "SELECT id FROM invoices") == [[2]]


def test_wrong_settings_fail_at_once() -> None:
    guard = Guard(Policy.from_dict(POLICY))
    with pytest.raises(ProxyConfigError, match="at least one"):
        SqlGuardMiddleware(guard, {})
    with pytest.raises(ProxyConfigError, match="both"):
        SqlGuardMiddleware(guard, {"q": "sql"}, allow=["q"])
    tracked = Guard(Policy.from_dict({**POLICY, "sensitive_tables": ["invoices"]}))
    with pytest.raises(ProxyConfigError, match="sensitive_tables"):
        SqlGuardMiddleware(tracked, {"q": "sql"})
