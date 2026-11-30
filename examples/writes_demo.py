"""Controlled writes demo: an agent deletes rows and `undo` brings them back.

Runs the real MCP server in memory against a fictional SQLite database, with an MCP client that
answers the approval prompt. No network, nothing is written outside a temporary directory.

    uv run python examples/writes_demo.py

What you see: the agent proposes a DELETE (nothing changes), the person approves, the rows are
gone, a second call without approval is refused, and `undo` restores the rows exactly.
"""

from __future__ import annotations

import json
import sqlite3
import tempfile
from pathlib import Path
from typing import Any

import anyio
from mcp import Client
from mcp.types import ElicitResult, TextContent

from sqlguardllm import Policy
from sqlguardllm.mcp_server import create_server

POLICY = Policy(
    dialect="sqlite",
    tables={"customers"},
    hidden_columns={"customers.email"},
    writes={"tables": {"customers": {"delete": True, "update": ["status"]}}, "max_rows": 10},
)


def build_database(path: Path) -> None:
    with sqlite3.connect(path) as conn:
        conn.executescript(
            "CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT, status TEXT, email TEXT);"
            "INSERT INTO customers VALUES (1,'Ada','active','ada@example.test'),"
            "(2,'Grace','churned','grace@example.test'),(3,'Linus','churned','linus@example.test');"
        )
    conn.close()


def count(path: Path) -> int:
    with sqlite3.connect(path) as conn:
        n = int(conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0])
    conn.close()
    return n


def text(result: Any) -> str:
    return "".join(b.text for b in result.content if isinstance(b, TextContent))


async def person(*_: Any) -> ElicitResult:
    print("   [person] sees the approval request and clicks Approve")
    return ElicitResult(action="accept", content={"approve": True})


async def agent(path: Path, ledger: Path) -> None:
    server = create_server(
        POLICY, f"sqlite:///{path}", write_database=f"sqlite:///{path}", ledger_path=ledger
    )
    async with (
        Client(server, mode="legacy", elicitation_callback=person) as approved,
        Client(server, mode="legacy") as unattended,
    ):
        print(f"1. customers in the table: {count(path)}")
        proposal = json.loads(
            text(
                await approved.call_tool(
                    "propose_write", {"sql": "DELETE FROM customers WHERE status = 'churned'"}
                )
            )
        )
        print(
            f"2. propose_write: {proposal['rows_affected']} rows would be deleted "
            f"(hidden column email is not shown); table still has {count(path)} rows"
        )
        blocked = await unattended.call_tool("apply_write", {"change_id": proposal["change_id"]})
        print(
            f"3. apply_write from a client that cannot ask the person: refused={blocked.is_error}"
        )
        print(f"   the table still has {count(path)} rows")
        await approved.call_tool("apply_write", {"change_id": proposal["change_id"]})
        print(f"4. apply_write after approval: the table has {count(path)} row")
        await approved.call_tool("undo", {"change_id": proposal["change_id"]})
        print(f"5. undo: the table has {count(path)} rows again, restored exactly")


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "demo.db"
        build_database(path)
        anyio.run(agent, path, Path(tmp) / "ledger.db")


if __name__ == "__main__":
    main()
