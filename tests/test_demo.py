"""``sqlguardllm mcp --demo``: a fictional database, a built-in policy and nothing to set up."""

from __future__ import annotations

import io
import os
import sqlite3
import sys
import tempfile
from pathlib import Path
from typing import Any

import anyio
import pytest
from mcp import Client, StdioServerParameters
from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, TextContent

from sqlguardllm.cli import main
from sqlguardllm.demo import DEMO_NOTICE, build_demo_database


def run_main(*args: str) -> tuple[int, str]:
    stderr = io.StringIO()
    code = main(list(args), stdout=io.StringIO(), stderr=stderr)
    return code, stderr.getvalue()


def text(result: CallToolResult) -> str:
    return "".join(block.text for block in result.content if isinstance(block, TextContent))


def db_path(url: str) -> Path:
    return Path(url.removeprefix("sqlite:///"))


def sums(path: Path) -> tuple[float, float]:
    """Total of branches 1 and 2, and of everything, read straight from the file."""
    with sqlite3.connect(path) as conn:
        visible = conn.execute("SELECT SUM(total) FROM invoices WHERE branch_id IN (1, 2)")
        everything = conn.execute("SELECT SUM(total) FROM invoices")
        return visible.fetchone()[0], everything.fetchone()[0]


def test_demo_over_stdio_with_no_other_arguments(tmp_path: Path) -> None:
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "sqlguardllm", "mcp", "--demo"],
        env={**os.environ, "DATABASE_URL": "sqlite:////nonexistent/ignored.db"},
    )
    expected_visible, expected_all = sums(db_path(build_demo_database(tmp_path)))
    assert expected_visible != expected_all

    async def go() -> tuple[Any, ...]:
        with anyio.fail_after(60):
            async with Client(params) as client:
                tables = await client.call_tool("list_tables", {})
                hidden = await client.call_tool("query", {"sql": "SELECT email FROM customers"})
                total = await client.call_tool("query", {"sql": "SELECT SUM(total) FROM invoices"})
                write = await client.call_tool("query", {"sql": "DELETE FROM invoices"})
                listed = await client.list_tools()
                return client.initialize_result.instructions, tables, hidden, total, write, listed

    instructions, tables, hidden, total, write, listed = anyio.run(go)
    assert instructions is not None
    assert DEMO_NOTICE in instructions
    assert all(DEMO_NOTICE in (tool.description or "") for tool in listed.tools)
    assert tables.structured_content is not None
    names = {table["name"] for table in tables.structured_content["tables"]}
    assert names == {"branches", "customers", "invoices"}
    assert "email" not in text(tables)
    assert hidden.is_error
    assert "hidden_column" in text(hidden)
    assert total.structured_content is not None
    assert total.structured_content["rows"] == [[expected_visible]]
    assert write.is_error
    assert "not_a_query" in text(write)


@pytest.mark.parametrize(
    ("extra", "flag"),
    [
        (["--db", "sqlite:///x.db"], "--db"),
        (["--policy", "examples/policy.yaml"], "--policy"),
        (["--context", '{"user": {"branches": [3]}}'], "--context"),
        (["--role", "manager"], "--role"),
    ],
)
def test_demo_cannot_be_combined(extra: list[str], flag: str) -> None:
    code, stderr = run_main("mcp", "--demo", *extra)
    assert code == 2
    assert f"--demo cannot be combined with {flag}" in stderr


def test_mcp_still_needs_a_policy_without_demo() -> None:
    code, stderr = run_main("mcp", "--db", "sqlite:///x.db")
    assert code == 2
    assert "--policy" in stderr


def test_demo_ignores_database_url_and_cleans_up(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("DATABASE_URL", "sqlite:////nonexistent/ignored.db")
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    started: list[MCPServer[Any]] = []
    monkeypatch.setattr(MCPServer, "run", lambda self, transport="stdio": started.append(self))
    code, stderr = run_main("mcp", "--demo")
    assert code == 0, stderr
    assert "fictional sample data" in stderr
    assert len(started) == 1
    assert list(tmp_path.iterdir()) == []  # the temporary directory is gone after the run


def test_the_database_is_fresh_on_every_start(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    first = db_path(build_demo_database(tmp_path / "a"))
    with sqlite3.connect(first) as conn:
        conn.execute("DELETE FROM invoices")
    second = db_path(build_demo_database(tmp_path / "b"))
    assert first != second
    assert sums(second)[1] > 0
    again = db_path(build_demo_database(tmp_path / "a"))  # rebuilding replaces the old file
    assert again == first
    assert sums(again)[1] > 0


def test_nothing_is_written_outside_the_directory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    target, cwd, home = tmp_path / "target", tmp_path / "cwd", tmp_path / "home"
    for folder in (target, cwd, home):
        folder.mkdir()
    monkeypatch.chdir(cwd)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    build_demo_database(target)
    assert [p.name for p in target.iterdir()] == ["demo.db"]
    assert list(cwd.iterdir()) == []
    assert list(home.iterdir()) == []
