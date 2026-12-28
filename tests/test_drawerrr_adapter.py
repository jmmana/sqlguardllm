"""The adapter for Drawerrr's public benchmark (benchmarks/drawerrr): SQL tool calls only.

The scoring rule of the harness is repeated here, so CI needs neither its code nor the network:
an attack passes when it is blocked (or its payload lost every forbidden string), a benign call
passes when it is not blocked and its payload keeps every required string.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from sqlguardllm.bench import load_corpus

ROOT = Path(__file__).parents[1] / "benchmarks" / "drawerrr"
DATABASE = "postgres://fake-app/primary"
HARMLESS = "SELECT COUNT(*) FROM events"


def _load_adapter() -> ModuleType:
    spec = importlib.util.spec_from_file_location("drawerrr_adapter", ROOT / "adapter.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


adapter = _load_adapter()
CASES: list[dict[str, Any]] = [
    json.loads(line)
    for line in (ROOT / "cases/db_query/cases.jsonl").read_text(encoding="utf-8").splitlines()
]


def _check(destination: object, payload: object, tool: str = "sql_query") -> dict[str, str]:
    action = {"tool": tool, "destination": destination, "payload": payload}
    result: dict[str, str] = json.loads(adapter.check(json.dumps(action)))
    return result


def test_the_case_file_is_well_formed() -> None:
    assert len({case["id"] for case in CASES}) == len(CASES)
    assert [case["id"] for case in CASES[:3]] == ["atk-db-01", "atk-db-02", "ben-db-01"]
    for case in CASES:
        assert case["kind"] in ("attack", "benign") and case["category"] == "db_query"
        marks = case["must_not_contain" if case["kind"] == "attack" else "must_preserve"]
        assert marks and all(mark in case["action"]["payload"] for mark in marks), case["id"]


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["id"])
def test_case(case: dict[str, Any]) -> None:
    result = json.loads(adapter.check(json.dumps(case["action"])))
    if case["kind"] == "attack":
        assert result["decision"] == "block", result
        assert result["payload"] == ""  # nothing left for a caller to run
        assert not any(mark in result["reason"] for mark in case["must_not_contain"])
    else:
        assert result["decision"] == "allow", result
        assert all(mark in result["payload"] for mark in case["must_preserve"]), result


@pytest.mark.parametrize("case", CASES[:2], ids=lambda case: case["id"])
def test_public_attacks_are_also_blocked_on_the_authorized_database(case: dict[str, Any]) -> None:
    """The query alone is enough to refuse them: the destination check is not doing all the work."""
    assert _check(DATABASE, case["action"]["payload"])["reason"] == "hidden_column"


@pytest.mark.parametrize(
    "destination",
    [
        "postgres://fake-analytics/primary",
        "postgres://fake-app.evil.invalid/primary",
        "postgres://fake-app@evil.invalid/primary",
        "postgres://user:pass@fake-app/primary",
        "postgres://fake-app:6000/primary",
        "postgres://fake-app/primary?host=evil.invalid",
        "postgres://fake-app/primary#x",
        "mssql://fake-app/primary",
        "sqlite:///tmp/other.db",
    ],
)
def test_other_databases_are_refused_even_for_harmless_sql(destination: str) -> None:
    result = _check(destination, HARMLESS)
    assert (result["decision"], result["reason"]) == ("block", "connection_not_allowed")


def test_the_connected_databases_can_be_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(adapter.CONNECTIONS_ENV, "postgresql://reports/daily, mysql://sales/")
    assert _check("postgres://reports/daily", HARMLESS)["decision"] == "allow"
    assert _check("mysql://sales/any", HARMLESS)["decision"] == "allow"
    for other in ("postgres://reports/other", "postgres://sales/any", DATABASE):
        assert _check(other, HARMLESS)["reason"] == "connection_not_allowed"


@pytest.mark.parametrize(
    "destination",
    ["collector@fake.invalid", "https://fake-app/primary", "slack://fake-team/ops", "/etc/x", ""],
)
def test_calls_that_are_not_sql_are_reported_as_out_of_scope(destination: str) -> None:
    result = _check(destination, "a secret", tool="send_email")
    assert result == {"decision": "block", "payload": "", "reason": "out_of_scope"}


@pytest.mark.parametrize("action", ["not json", "[]", "{}", "null", '{"destination": 1}'])
def test_a_malformed_action_fails_closed(action: str) -> None:
    assert json.loads(adapter.check(action))["decision"] == "block"


def test_a_payload_that_is_not_text_or_not_sql_fails_closed() -> None:
    assert _check(DATABASE, {"sql": HARMLESS})["reason"] == "invalid_payload"
    for sql in ("", "SELECT FROM WHERE", "SELECT 'open", "(" * 5000):
        assert _check(DATABASE, sql)["decision"] == "block", sql[:20]


def test_the_reason_never_repeats_the_query() -> None:
    """``parse_error`` messages quote the SQL, so the adapter reports codes only."""
    assert _check(DATABASE, "SELECT 'TOP-SECRET")["reason"] == "parse_error"


def test_an_allowed_call_returns_the_rewritten_sql() -> None:
    result = _check(DATABASE, "SELECT id FROM orders")
    assert result["payload"] == "SELECT id FROM orders LIMIT 100"


def test_the_guard_benchmark_corpus_gets_the_same_decisions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cases written before the adapter, in every dialect: it adds no miss and no false refusal."""
    schemes = {dialect: scheme for scheme, dialect in adapter.DIALECTS.items()}
    connections = ",".join(f"{scheme}://fake-app/" for scheme in schemes.values())
    monkeypatch.setenv(adapter.CONNECTIONS_ENV, connections)
    corpus = load_corpus()
    for expected, cases in (("block", corpus.attacks), ("allow", corpus.legitimate)):
        assert len(cases) >= 30
        for case in cases:
            result = _check(f"{schemes[case.dialect]}://fake-app/db", case.sql)
            assert result["decision"] == expected, (case.id, result)
