"""Controlled-write tools of the MCP server: listing, approval, undo and refusals."""

from __future__ import annotations

import sqlite3
import stat
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import anyio
import pytest
from mcp import Client
from mcp.client.context import ClientRequestContext
from mcp.types import ElicitRequestParams, ElicitResult, ErrorData

from sqlguardllm import Policy
from sqlguardllm.cli import main
from sqlguardllm.mcp_server import create_server

Callback = Callable[[ClientRequestContext, ElicitRequestParams], Awaitable[Any]]

UPDATE = "UPDATE orders SET status = 'done' WHERE id = 1"


def _db(tmp_path: Path, name: str = "app.db") -> str:
    path = tmp_path / name
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE orders (id INTEGER PRIMARY KEY, status TEXT, secret TEXT)")
    conn.execute("INSERT INTO orders VALUES (1, 'new', 'hush')")
    conn.commit()
    conn.close()
    return f"sqlite:///{path}"


def _policy(approval: str = "required", writes: bool = True) -> Policy:
    data: dict[str, Any] = {
        "dialect": "sqlite",
        "tables": ["orders"],
        "hidden_columns": ["orders.secret"],
    }
    if writes:
        data["writes"] = {
            "tables": {"orders": {"update": ["status"]}},
            "max_rows": 5,
            "approval": approval,
        }
    return Policy.from_dict(data)


def _status(url: str) -> str:
    conn = sqlite3.connect(url.removeprefix("sqlite:///"))
    try:
        return str(conn.execute("SELECT status FROM orders WHERE id = 1").fetchone()[0])
    finally:
        conn.close()


def _answer(action: str, approve: bool = True) -> Callback:
    async def callback(
        context: ClientRequestContext, params: ElicitRequestParams
    ) -> ElicitResult | ErrorData:
        if action == "accept":
            return ElicitResult(action="accept", content={"approve": approve})
        return ElicitResult(action="cancel" if action == "cancel" else "decline")

    return callback


async def _tools(client: Client) -> set[str]:
    return {tool.name for tool in (await client.list_tools()).tools}


async def _propose(client: Client) -> str:
    proposal = await client.call_tool("propose_write", {"sql": UPDATE})
    assert proposal.structured_content is not None
    return str(proposal.structured_content["change_id"])


def _server(url: str, tmp_path: Path, policy: Policy | None = None) -> Any:
    return create_server(
        policy if policy is not None else _policy(),
        url,
        write_database=url,
        ledger_path=tmp_path / "ledger.db",
    )


def test_write_tools_not_listed_without_writes(tmp_path: Path) -> None:
    url = _db(tmp_path)
    server = create_server(_policy(writes=False), url, write_database=url)

    async def go() -> None:
        async with Client(server) as client:
            assert not {"propose_write", "apply_write", "undo"} & await _tools(client)

    anyio.run(go)


def test_write_tools_not_listed_without_write_database(tmp_path: Path) -> None:
    url = _db(tmp_path)
    server = create_server(_policy(), url)

    async def go() -> None:
        async with Client(server) as client:
            assert not {"propose_write", "apply_write", "undo"} & await _tools(client)

    anyio.run(go)
    assert not (tmp_path / "ledger.db").exists()


def test_write_tools_listed_with_both(tmp_path: Path) -> None:
    url = _db(tmp_path)
    server = _server(url, tmp_path)

    async def go() -> None:
        async with Client(server) as client:
            assert {"propose_write", "apply_write", "undo"} <= await _tools(client)
            assert "after the person approves" in (server.instructions or "")

    anyio.run(go)
    mode = stat.S_IMODE((tmp_path / "ledger.db").stat().st_mode)
    assert mode == 0o600


def test_propose_leaves_data_and_hides_columns(tmp_path: Path) -> None:
    url = _db(tmp_path)
    server = _server(url, tmp_path)

    async def go() -> None:
        async with Client(server) as client:
            result = await client.call_tool("propose_write", {"sql": UPDATE})
            data = result.structured_content
            assert data is not None
            assert data["rows_affected"] == 1
            assert data["operation"] == "update"
            assert "secret" not in str(data["preview_before"])

    anyio.run(go)
    assert _status(url) == "new"


def test_apply_with_accepting_callback(tmp_path: Path) -> None:
    url = _db(tmp_path)
    server = _server(url, tmp_path)

    async def go() -> None:
        async with Client(server, mode="legacy", elicitation_callback=_answer("accept")) as client:
            change = await _propose(client)
            result = await client.call_tool("apply_write", {"change_id": change})
            assert not result.is_error, str(result.content)

    anyio.run(go)
    assert _status(url) == "done"


@pytest.mark.parametrize("action", ["decline", "cancel"])
def test_apply_refused_when_not_accepted(tmp_path: Path, action: str) -> None:
    url = _db(tmp_path)
    server = _server(url, tmp_path)

    async def go() -> None:
        async with Client(server, mode="legacy", elicitation_callback=_answer(action)) as client:
            change = await _propose(client)
            result = await client.call_tool("apply_write", {"change_id": change})
            assert result.is_error

    anyio.run(go)
    assert _status(url) == "new"


def test_apply_refused_when_approve_false(tmp_path: Path) -> None:
    url = _db(tmp_path)
    server = _server(url, tmp_path)

    async def go() -> None:
        callback = _answer("accept", approve=False)
        async with Client(server, mode="legacy", elicitation_callback=callback) as client:
            change = await _propose(client)
            result = await client.call_tool("apply_write", {"change_id": change})
            assert result.is_error

    anyio.run(go)
    assert _status(url) == "new"


def test_apply_refused_without_elicitation_capability(tmp_path: Path) -> None:
    url = _db(tmp_path)
    server = _server(url, tmp_path)

    async def go() -> None:
        async with Client(server) as client:
            change = await _propose(client)
            result = await client.call_tool("apply_write", {"change_id": change})
            assert result.is_error

    anyio.run(go)
    assert _status(url) == "new"


def test_approval_none_applies_without_elicitation(tmp_path: Path) -> None:
    url = _db(tmp_path)
    server = _server(url, tmp_path, _policy("none"))

    async def go() -> None:
        async with Client(server) as client:
            change = await _propose(client)
            result = await client.call_tool("apply_write", {"change_id": change})
            assert not result.is_error, str(result.content)

    anyio.run(go)
    assert _status(url) == "done"


def test_undo_with_approval_restores_the_row(tmp_path: Path) -> None:
    url = _db(tmp_path)
    server = _server(url, tmp_path)

    async def go() -> None:
        async with Client(server, mode="legacy", elicitation_callback=_answer("accept")) as client:
            change = await _propose(client)
            applied = await client.call_tool("apply_write", {"change_id": change})
            assert not applied.is_error, str(applied.content)
            assert _status(url) == "done"
            undone = await client.call_tool("undo", {"change_id": change})
            assert undone.structured_content == {"undone": True, "change_id": change}

    anyio.run(go)
    assert _status(url) == "new"


def test_policy_violation_returns_codes(tmp_path: Path) -> None:
    url = _db(tmp_path)
    server = _server(url, tmp_path)

    async def go() -> None:
        async with Client(server) as client:
            result = await client.call_tool(
                "propose_write", {"sql": "UPDATE orders SET secret = 'x' WHERE id = 1"}
            )
            assert result.is_error
            text = str(result.content)
            assert "write_column_not_allowed" in text
            assert "hush" not in text

    anyio.run(go)


def test_demo_with_write_db_is_a_usage_error(tmp_path: Path) -> None:
    code = main(["mcp", "--demo", "--write-db", f"sqlite:///{tmp_path / 'w.db'}"])
    assert code == 2


def test_demo_with_ledger_is_a_usage_error(tmp_path: Path) -> None:
    assert main(["mcp", "--demo", "--ledger", str(tmp_path / "l.db")]) == 2
