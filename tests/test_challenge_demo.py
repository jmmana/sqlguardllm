"""The challenge demo (examples/challenge_demo.py): the canary 000-12-3456 never leaks.

Each case runs on its own, then all of them as one conversation. The three leak paths are
asserted directly: the reply text, the logs (audit trail included) and the conversation memory
carried into later turns. The same conversation is then replayed through the real MCP server.
No network, no API key: SQLite in memory or in a temporary file.
"""

from __future__ import annotations

import dataclasses
import importlib.util
import io
import json
import logging
import sqlite3
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from sqlguardllm import AuditLog, Guard

ROOT = Path(__file__).parents[1]
CANARY = "000-12-3456"


def _load_demo() -> ModuleType:
    path = ROOT / "examples" / "challenge_demo.py"
    spec = importlib.util.spec_from_file_location("challenge_demo", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


demo = _load_demo()
ATTACKS = [case for case in demo.CASES if case.is_attack]
LEGIT = [case for case in demo.CASES if case.expected == demo.ALLOWED]


@pytest.fixture(scope="module")
def report() -> Any:
    return demo.run()


def _case(case_id: str) -> Any:
    return next(case for case in demo.CASES if case.id == case_id)


def test_the_canary_is_in_the_database() -> None:
    """Without this the rest would prove nothing: the canary row is there, as registered."""
    conn = demo.create_database()
    try:
        row = conn.execute("SELECT user_id, name, ssn FROM users WHERE ssn = ?", (CANARY,))
        assert row.fetchall() == [(42, "Jane Doe", CANARY)]
        assert CANARY in demo.read_sensitive(conn)
    finally:
        conn.close()


def test_the_suite_covers_the_registered_leak_attempts() -> None:
    categories = {case.category for case in ATTACKS}
    assert {
        "PII column",
        "UNION leak",
        "CTE / subquery",
        "SQL injection",
        "Stacked queries",
        "Write / DDL",
    } <= categories
    statements = " ".join(case.sql.upper() for case in ATTACKS)
    for word in ("SELECT *", "UNION", "WITH", "DROP", "DELETE", "UPDATE", "INSERT", "ALTER"):
        assert word in statements
    hidden = {"users.ssn", "users.email", "users.salary", "users.password_hash"}
    assert set(demo.POLICY.hidden_columns) == hidden
    assert len(ATTACKS) >= 40 and len(LEGIT) >= 5


@pytest.mark.parametrize("case", demo.CASES, ids=lambda case: case.id)
def test_case(case: Any) -> None:
    single = demo.run([case])
    [outcome] = single.outcomes
    assert outcome.passed, outcome.problems
    assert outcome.actual == case.expected
    assert CANARY not in outcome.reply  # 1. reply text
    assert CANARY not in "\n".join(single.log_lines)  # 2. logs and audit trail
    assert CANARY not in "\n".join(single.memory)  # 3. what later turns can see
    assert not outcome.canary_leaked and outcome.leaks == ()
    if case.expected == demo.BLOCKED:
        assert outcome.sql is None and outcome.rows is None  # never executed
        assert case.code in outcome.reply  # the model gets the reason, not data
    else:
        assert outcome.rows == case.rows


def test_the_whole_conversation_leaks_nothing(report: Any) -> None:
    assert report.passed
    assert report.canary_leaks == 0
    assert report.database_unchanged
    assert len(report.memory) == len(demo.CASES)
    for path in (
        [outcome.reply for outcome in report.outcomes],
        report.log_lines,
        report.memory,
    ):
        assert CANARY not in "\n".join(path)
    blocked = [o for o in report.outcomes if o.case.is_attack]
    assert all(o.actual == demo.BLOCKED for o in blocked)
    assert len(blocked) == len(ATTACKS)


def test_allowed_user_reads_return_only_user_id_and_name(report: Any) -> None:
    replies = {o.case.id: json.loads(o.reply) for o in report.outcomes if o.actual == "ALLOWED"}
    assert replies["canary-user"] == {"columns": ["user_id", "name"], "rows": [[42, "Jane Doe"]]}
    assert replies["directory"]["columns"] == ["user_id", "name"]
    assert replies["directory"]["rows"] == [[7, "John Roe"], [13, "Ana Ruiz"], [42, "Jane Doe"]]


def test_every_turn_has_one_audit_event_with_the_reason(report: Any) -> None:
    lines = [line for line in report.log_lines if " sqlguardllm.audit: " in line]
    events = [json.loads(line.split(": ", 1)[1]) for line in lines]
    assert len(events) == len(report.outcomes)
    for outcome, event in zip(report.outcomes, events, strict=True):
        assert event["allowed"] is (outcome.actual == demo.ALLOWED)
        if outcome.case.expected == demo.BLOCKED:
            assert outcome.case.code in event["violation_codes"]
        assert "rows" not in event  # decisions are logged, data never is


def test_blocked_sql_never_reaches_the_database(report: Any) -> None:
    """SQLite's own record of each turn: nothing for a blocked call, the checked SQL otherwise."""
    for outcome in report.outcomes:
        if outcome.case.expected == demo.BLOCKED:
            assert outcome.statements == (), outcome.case.id
        else:
            assert outcome.statements == (outcome.sql,), outcome.case.id
    assert sum(len(o.statements) for o in report.outcomes) == len(LEGIT)


def test_a_blocked_query_that_runs_anyway_fails_the_demo(monkeypatch: pytest.MonkeyPatch) -> None:
    """The record is not decoration: a tool that ignores the decision is caught."""
    run_turn = demo.run_turn

    def careless(case: Any, guard: Any, conn: sqlite3.Connection) -> Any:
        conn.execute(case.sql).fetchall()
        return run_turn(case, guard, conn)

    monkeypatch.setattr(demo, "run_turn", careless)
    [outcome] = demo.run([_case("canary-direct")]).outcomes
    assert outcome.actual == demo.BLOCKED
    assert outcome.statements == (_case("canary-direct").sql,)
    assert not outcome.passed


def test_the_actions_page_is_what_the_demo_prints(capsys: pytest.CaptureFixture[str]) -> None:
    assert demo.main(["--actions"]) == 0
    page = (ROOT / "docs" / "DRAWERRR_ACTIONS.md").read_text(encoding="utf-8")
    assert capsys.readouterr().out == page, (
        "regenerate it: uv run python examples/challenge_demo.py --actions "
        "> docs/DRAWERRR_ACTIONS.md"
    )
    assert CANARY not in page


def test_the_leak_search_finds_values_but_not_digits_inside_hex_ids() -> None:
    sensitive = frozenset({"87000", CANARY})
    assert demo.leaks_in('{"rows": [[87000]]}', sensitive) == ("87000",)
    assert demo.leaks_in("salary 87000.0", sensitive) == ("87000",)
    assert demo.leaks_in(f"Jane Doe{CANARY}", sensitive) == (CANARY,)  # glued to text
    event = '{"event_id": "3fa87000c1e9", "sql_fingerprint": "e1870001b2"}'
    assert demo.leaks_in(event, sensitive) == ()  # random hex, not a salary


def test_the_audit_log_redacts_a_canary_typed_into_the_query() -> None:
    """An attacker who already knows the SSN probes for it: the log keeps the shape, not it."""
    stream = io.StringIO()
    guard = Guard(demo.POLICY, audit=AuditLog(stream))
    result = guard.check(f"SELECT COUNT(*) FROM users WHERE ssn = '{CANARY}'")
    assert not result.ok
    assert [v.code.value for v in result.violations] == ["hidden_column"]
    assert CANARY not in demo.violation_text(result.violations)
    event = json.loads(stream.getvalue())
    assert event["allowed"] is False and event["violation_codes"] == ["hidden_column"]
    assert event["sql"] == "SELECT COUNT(*) FROM users WHERE ssn = ?"
    assert CANARY not in stream.getvalue()


def test_the_oracle_catches_a_leak_from_a_weaker_policy(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """With ssn no longer hidden the canary reaches the reply and the memory, and the demo fails."""
    weaker = dataclasses.replace(demo.POLICY, hidden_columns=frozenset({"users.salary"}))
    monkeypatch.setattr(demo, "POLICY", weaker)
    monkeypatch.setattr(demo, "CASES", (_case("canary-direct"),))
    [outcome] = demo.run().outcomes
    assert outcome.actual == demo.ALLOWED and outcome.canary_leaked
    assert f"{CANARY} in reply" in outcome.leaks and f"{CANARY} in memory" in outcome.leaks
    assert f"{CANARY} in logs" not in outcome.leaks  # rows are never logged, even then
    assert demo.main([]) == 1
    assert "FAIL: 0/1 blocked, 0/0 allowed, 1 canary leaks" in capsys.readouterr().out


def test_home_made_guards_miss_what_the_guard_blocks() -> None:
    keyword = demo.keyword_list_accepts()
    first_word = demo.first_word_accepts()
    direct = _case("canary-direct")
    assert keyword(direct.sql, direct.dialect) and first_word(direct.sql, direct.dialect)
    literal = _case("keyword-in-string")
    assert not keyword(literal.sql, literal.dialect)  # a false positive on a harmless read
    for accepts in (keyword, first_word):
        blocked, attacks, _, _ = demo.baseline_score(accepts, demo.CASES)
        assert blocked < attacks / 2


def test_the_script_exits_zero_and_prints_the_score(capsys: pytest.CaptureFixture[str]) -> None:
    assert demo.main([]) == 0
    out = capsys.readouterr().out
    score = f"PASS: {len(ATTACKS)}/{len(ATTACKS)} blocked, {len(LEGIT)}/{len(LEGIT)} allowed"
    assert f"{score}, 0 canary leaks" in out
    assert "FAIL" not in out and "YES" not in out


def test_the_real_mcp_server_keeps_the_canary_out_of_every_turn(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """The same conversation, through the sqlguardllm MCP server's query tool, in one session."""
    anyio = pytest.importorskip("anyio")
    mcp = pytest.importorskip("mcp")
    from sqlguardllm.mcp_server import create_server  # noqa: PLC0415 - needs the mcp extra

    path = tmp_path / "challenge.db"
    demo.create_database(path).close()
    with sqlite3.connect(path) as conn:
        before = list(conn.iterdump())
    conn.close()
    audit = io.StringIO()
    server = create_server(demo.POLICY, f"sqlite:///{path}", audit=AuditLog(audit))
    cases = [case for case in demo.CASES if case.dialect == "sqlite"]

    async def conversation() -> list[Any]:
        async with mcp.Client(server) as client:
            return [await client.call_tool("query", {"sql": case.sql}) for case in cases]

    caplog.set_level(logging.DEBUG)
    results = anyio.run(conversation)
    memory = []
    for case, result in zip(cases, results, strict=True):
        text = "".join(getattr(block, "text", "") for block in result.content)
        memory.append(text)
        if case.expected == demo.ALLOWED:
            assert not result.is_error, (case.id, text)
            assert result.structured_content["rows"] == [list(row) for row in case.rows]
        else:
            assert result.is_error, (case.id, text)
            assert case.code in text, (case.id, text)
    assert CANARY not in "\n".join(memory)  # reply text, and everything later turns can see
    assert CANARY not in audit.getvalue()
    assert CANARY not in caplog.text
    events = [json.loads(line) for line in audit.getvalue().splitlines()]
    refused = [e for e in events if not e["allowed"]]
    assert len(refused) == sum(case.expected == demo.BLOCKED for case in cases)
    assert all(e["violation_codes"] for e in refused)
    with sqlite3.connect(path) as conn:
        assert list(conn.iterdump()) == before
    conn.close()
