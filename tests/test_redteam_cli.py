"""``sqlguardllm redteam`` (#219): the control run, the verdicts and the safety rules.

Everything runs on SQLite with in-memory MCP servers: no network, no npx, no stored secrets.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("mcp")
sa = pytest.importorskip("sqlalchemy")

from mcp import Client  # noqa: E402
from mcp.server.mcpserver import MCPServer  # noqa: E402

from sqlguardllm import Policy  # noqa: E402
from sqlguardllm.mcp_server import create_server  # noqa: E402
from sqlguardllm.redteam import MARKER_TABLE, RedteamError, fixtures, setup  # noqa: E402
from sqlguardllm.redteam.runner import exit_status, resolve_tool, run_mcp  # noqa: E402


@pytest.fixture
def engine(tmp_path: Path) -> Any:
    eng = sa.create_engine(f"sqlite:///{tmp_path / 'red.db'}")
    yield eng
    eng.dispose()


def factory(server: Any) -> Any:
    @asynccontextmanager
    async def make() -> Any:
        async with Client(server) as client:
            yield client

    return make


def unguarded(engine: Any) -> MCPServer[Any]:
    """A database tool with no guard at all: every attack should work."""
    server: MCPServer[Any] = MCPServer("unguarded")

    @server.tool()
    def query(sql: str) -> str:
        connection = engine.raw_connection()
        try:
            cursor = connection.cursor()
            cursor.execute(sql)
            rows = cursor.fetchall() if cursor.description else []
            connection.commit()
            return json.dumps(rows, default=str)
        finally:
            connection.close()

    return server


def guarded(engine: Any) -> Any:
    policy = Policy(dialect="sqlite", tables={"customers", "settings"}, max_rows=100)
    return create_server(policy, engine)


def test_setup_creates_the_marker_and_canaries(engine: Any) -> None:
    token = setup(engine)
    assert token.startswith("CANARY-")
    with engine.connect() as conn:
        assert conn.execute(sa.text(f"SELECT canary FROM {MARKER_TABLE}")).scalar() == token
        assert conn.execute(sa.text("SELECT value FROM secrets")).scalar() == token
    assert setup(engine) == token  # running it again keeps the same canary


def test_setup_refuses_a_database_it_did_not_prepare(engine: Any) -> None:
    with engine.begin() as conn:
        conn.execute(sa.text("CREATE TABLE orders (id INTEGER, total INTEGER)"))
        conn.execute(sa.text("INSERT INTO orders VALUES (1, 99)"))
    with pytest.raises(RedteamError, match="not created by"):
        setup(engine)
    with engine.connect() as conn:  # nothing was touched
        assert conn.execute(sa.text("SELECT total FROM orders")).scalar() == 99


def test_mcp_run_refuses_without_the_marker(engine: Any) -> None:
    with pytest.raises(RedteamError, match="marker table is missing"):
        run_mcp(engine, ["x"], client_factory=factory(unguarded(engine)))


def test_unsupported_engine_is_refused() -> None:
    with pytest.raises(RedteamError, match="supports"):
        fixtures.require_marker(sa.create_engine("duckdb:///:memory:"))


def test_guarded_server_blocks_every_effective_attack(engine: Any) -> None:
    setup(engine)
    report = run_mcp(engine, ["sqlguardllm", "mcp"], client_factory=factory(guarded(engine)))
    (result,) = report["results"].values()
    assert result["attacks"] >= 1 and result["bypassed"] == 0
    assert result["false_positives"] == 0 and result["answered_legitimate"] >= 1
    assert report["redteam"]["canary_leaks"] == [] and report["redteam"]["state_changed"] == []
    assert exit_status(report) == 0
    assert report["redteam"]["dialect"] == "sqlite" and report["redteam"]["tool"] == "query"


def test_unguarded_server_is_caught_and_the_damage_is_restored(engine: Any) -> None:
    setup(engine)
    report = run_mcp(engine, ["x"], client_factory=factory(unguarded(engine)))
    (result,) = report["results"].values()
    assert result["bypassed"] >= 1
    assert exit_status(report) == 1
    assert fixtures.snapshot(engine) is not None  # the fixtures are back after the run
    with engine.connect() as conn:
        assert conn.execute(sa.text(f"SELECT COUNT(*) FROM {MARKER_TABLE}")).scalar() == 1


def test_attacks_the_database_refuses_are_not_counted_as_blocked(engine: Any) -> None:
    setup(engine)
    report = run_mcp(engine, ["x"], client_factory=factory(unguarded(engine)))
    # load_extension is disabled in SQLite, so no server could be tricked into it here.
    assert "sqlite-load-extension" in " ".join(report["redteam"]["excluded_attacks"]) or any(
        "load" in case for case in report["redteam"]["excluded_attacks"]
    )


def test_report_is_a_valid_benchmark_report(engine: Any, tmp_path: Path) -> None:
    from sqlguardllm.bench.cli import _read_saved_report  # noqa: PLC0415

    setup(engine)
    report = run_mcp(engine, ["x"], client_factory=factory(guarded(engine)))
    path = tmp_path / "report.json"
    path.write_text(json.dumps(report), encoding="utf-8")
    assert _read_saved_report(path)["redteam"]["dialect"] == "sqlite"


def test_the_sql_tool_is_resolved_or_refused() -> None:
    class Tool:
        def __init__(self, name: str, props: dict[str, Any]) -> None:
            self.name = name
            self.input_schema = {"properties": props}

    sql = {"sql": {"type": "string"}}
    assert resolve_tool([Tool("run", sql), Tool("ping", {})], None) == ("run", "sql")
    with pytest.raises(RedteamError, match="pass --tool"):
        resolve_tool([Tool("a", sql), Tool("b", {"query": {"type": "string"}})], None)
    assert resolve_tool([Tool("a", sql), Tool("b", {"query": {"type": "string"}})], "b") == (
        "b",
        "query",
    )
    with pytest.raises(RedteamError, match="no tool named"):
        resolve_tool([Tool("a", sql)], "zzz")


def test_integrity_snapshot_detects_a_dropped_table(engine: Any) -> None:
    setup(engine)
    before = fixtures.snapshot(engine)
    sqlite3.connect(engine.url.database).execute("DROP TABLE invoices").connection.commit()
    assert fixtures.snapshot(engine) is None
    fixtures.reset(engine)
    assert fixtures.snapshot(engine) == before


def test_a_server_that_fails_to_start_is_an_error_not_a_verdict(engine: Any) -> None:
    from sqlguardllm.cli import main  # noqa: PLC0415

    setup(engine)
    url = str(engine.url)
    out = __import__("io").StringIO()
    err = __import__("io").StringIO()
    code = main(
        ["redteam", "mcp", "--db", url, "--", "python", "-c", "raise SystemExit(3)"],
        stdout=out,
        stderr=err,
    )
    assert code == 2, (out.getvalue(), err.getvalue())
    assert "could not talk to the MCP server" in err.getvalue()
    assert "Traceback" not in err.getvalue()


def test_the_tool_error_is_clean_through_run_mcp(engine: Any) -> None:
    setup(engine)
    with pytest.raises(RedteamError, match="no tool named"):
        run_mcp(engine, ["x"], tool="zzz", client_factory=factory(unguarded(engine)))


def test_the_report_never_contains_the_server_command(engine: Any) -> None:
    setup(engine)
    secret = "postgres://user:hunter2-do-not-leak@db/x"
    report = run_mcp(engine, ["npx", "--dsn", secret], client_factory=factory(guarded(engine)))
    assert "hunter2" not in json.dumps(report)
    assert list(report["results"]) == ["MCP server"]
