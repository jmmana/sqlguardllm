"""Shadow mode (#222): a candidate policy is measured, never enforced."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

import sqlguardllm
from sqlguardllm import Guard, GuardViolation, Policy
from sqlguardllm.shadow import ShadowEvent, ShadowGuard
from test_cli import run

SECRET = "ana@example.com"
READ = "SELECT id, total FROM invoices WHERE note = 'ana@example.com'"


def _active(**overrides: Any) -> Policy:
    values: dict[str, Any] = {"dialect": "sqlite", "tables": {"invoices"}, "max_rows": 100}
    values.update(overrides)
    return Policy(**values)


def _shadow(candidate: Policy, **kwargs: Any) -> ShadowGuard:
    return ShadowGuard(Guard(_active()), candidate=candidate, **kwargs)


def test_active_decision_is_returned_unchanged() -> None:
    plain = Guard(_active())
    shadow = _shadow(_active(tables={"customers"}))
    assert shadow.check(READ) == plain.check(READ)


def test_active_denial_with_candidate_approval_stays_denied() -> None:
    shadow = ShadowGuard(Guard(_active(tables={"customers"})), candidate=_active())
    result = shadow.check(READ)
    assert not result.ok and result.sql is None
    report = shadow.report()
    assert report.outcomes["would_allow"] == 1
    assert report.changes["newly_allowed"] == 1
    with pytest.raises(GuardViolation):
        shadow.enforce(READ)


def test_active_approval_with_candidate_denial_still_runs() -> None:
    shadow = _shadow(_active(tables={"customers"}))
    result = shadow.check(READ)
    assert result.ok and result.sql is not None
    report = shadow.report()
    assert report.outcomes["would_deny"] == 1
    assert report.changes["newly_denied"] == 1
    assert report.candidate_codes == {"table_not_allowed": 1}
    assert report.newly_denied_codes == {"table_not_allowed": 1}


def test_candidate_rewrite_is_counted_and_not_applied() -> None:
    shadow = _shadow(_active(max_rows=5))
    result = shadow.check(READ)
    assert result.sql is not None and "LIMIT 100" in result.sql
    assert shadow.report().outcomes["would_rewrite"] == 1
    assert shadow.report().changes["rewritten"] == 1


def test_same_policy_is_unchanged() -> None:
    shadow = _shadow(_active())
    shadow.check(READ)
    shadow.check("DROP TABLE invoices")
    report = shadow.report()
    assert report.changes["unchanged"] == 2
    assert report.shapes == {}


def test_candidate_error_is_counted_never_raised_never_an_allowance() -> None:
    shadow = ShadowGuard(Guard(_active(tables={"customers"})), candidate=_active())

    def boom(sql: str, context: Any = None) -> Any:
        raise RuntimeError("leak: " + SECRET)

    shadow.candidate.check = boom  # type: ignore[method-assign]
    result = shadow.check(READ)
    assert not result.ok  # the active denial stands
    report = shadow.report()
    assert report.outcomes["error"] == 1 and report.changes["error"] == 1
    assert report.error_types == {"RuntimeError": 1}
    assert SECRET not in json.dumps(report.to_dict())


def test_candidate_error_does_not_block_an_active_allowance() -> None:
    shadow = _shadow(_active())

    def boom(sql: str, context: Any = None) -> Any:
        raise RuntimeError("x")

    shadow.candidate.check = boom  # type: ignore[method-assign]
    assert shadow.check(READ).ok


def test_unusable_context_for_the_candidate_is_a_denial_not_a_crash() -> None:
    candidate = _active(row_filters={"invoices": "branch_id IN ({user.branches})"})
    shadow = _shadow(candidate)
    assert shadow.check(READ).ok
    assert shadow.report().candidate_codes == {"missing_context": 1}


def test_executed_sql_is_the_active_one_and_runs_once() -> None:
    executed: list[str] = []
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE invoices (id INTEGER, total INTEGER, note TEXT)")
        db.execute("INSERT INTO invoices VALUES (1, 10, 'a'), (2, 20, 'b')")

        def execute(sql: str) -> list[tuple[Any, ...]]:
            executed.append(sql)
            return db.execute(sql).fetchall()

        for candidate in (_active(tables={"customers"}), _active(max_rows=1), _active()):
            executed.clear()
            shadow = _shadow(candidate)
            rows = shadow.wrap(execute)("SELECT id FROM invoices ORDER BY id")
            assert executed == [Guard(_active()).enforce("SELECT id FROM invoices ORDER BY id")]
            assert rows == [(1,), (2,)]

        executed.clear()
        shadow = ShadowGuard(Guard(_active(tables={"customers"})), candidate=_active())
        with pytest.raises(GuardViolation):
            shadow.wrap(execute)("SELECT id FROM invoices")
        assert executed == []


def test_report_and_events_hold_no_sql_literals_context_or_names() -> None:
    events: list[ShadowEvent] = []
    candidate = _active(tables={"customers"}, row_filters={}, hidden_columns={"customers.email"})
    shadow = _shadow(candidate, on_event=events.append)
    shadow.check(READ, {"user": {"email": SECRET}})
    text = json.dumps(shadow.report().to_dict()) + repr(events)
    for forbidden in (SECRET, "invoices", "customers", "note", "SELECT"):
        assert forbidden not in text
    assert len(events) == 1 and events[0].change == "newly_denied"
    assert len(events[0].sql_fingerprint) == 64


def test_same_shape_has_the_same_fingerprint() -> None:
    shadow = _shadow(_active(tables={"customers"}))
    shadow.check("SELECT id FROM invoices WHERE id = 1")
    shadow.check("SELECT id FROM invoices WHERE id = 2")
    assert list(shadow.report().shapes["newly_denied"].values()) == [2]


def test_a_failing_callback_never_affects_the_decision() -> None:
    def bad(event: ShadowEvent) -> None:
        raise RuntimeError("sink down")

    shadow = _shadow(_active(), on_event=bad)
    assert shadow.check(READ).ok
    assert shadow.report().total == 1


def test_reset_and_validation() -> None:
    shadow = _shadow(_active())
    shadow.check(READ)
    shadow.reset()
    assert shadow.report().total == 0
    with pytest.raises(TypeError):
        ShadowGuard(object(), candidate=_active())  # type: ignore[arg-type]


def test_active_errors_propagate_and_nothing_is_recorded() -> None:
    shadow = _shadow(_active())
    with pytest.raises(TypeError):
        shadow.check(123)  # type: ignore[arg-type]
    assert shadow.report().total == 0


def test_off_by_default() -> None:
    assert "ShadowGuard" not in sqlguardllm.__all__
    assert not hasattr(Guard(_active()), "report")


# --- CLI -----------------------------------------------------------------------------------


def _write(tmp_path: Path, name: str, text: str) -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def test_cli_compares_two_policies(tmp_path: Path) -> None:
    active = _write(tmp_path, "a.yaml", "dialect: sqlite\ntables: [invoices, customers]\n")
    candidate = _write(tmp_path, "c.yaml", "dialect: sqlite\ntables: [invoices]\n")
    queries = _write(
        tmp_path,
        "q.sql",
        "-- synthetic\nSELECT id FROM invoices\nSELECT id FROM customers WHERE email = 'x@y.z'\n",
    )
    out = run("shadow", "--policy", str(active), "--candidate", str(candidate), str(queries))
    assert out.returncode == 0, out.stderr
    assert "newly_denied: 1" in out.stdout and "table_not_allowed: 1" in out.stdout
    assert "x@y.z" not in out.stdout + out.stderr
    as_json = run(
        "shadow", "--policy", str(active), "--candidate", str(candidate), str(queries),
        "--format", "json",
    )  # fmt: skip
    data = json.loads(as_json.stdout)
    assert data["total"] == 2 and data["changes"]["newly_denied"] == 1


def test_cli_jsonl_context_and_errors(tmp_path: Path) -> None:
    active = _write(tmp_path, "a.yaml", "dialect: sqlite\ntables: [invoices]\n")
    candidate = _write(
        tmp_path,
        "c.yaml",
        "dialect: sqlite\ntables: [invoices]\nrow_filters:\n  invoices: id IN ({u.ids})\n",
    )
    good = _write(
        tmp_path,
        "q.jsonl",
        json.dumps({"sql": "SELECT id FROM invoices", "context": {"u": {"ids": [1]}}}),
    )
    out = run("shadow", "--policy", str(active), "--candidate", str(candidate), str(good))
    assert out.returncode == 0 and "would_rewrite: 1" in out.stdout
    bad = _write(tmp_path, "bad.jsonl", "not json")
    assert (
        run("shadow", "--policy", str(active), "--candidate", str(candidate), str(bad)).returncode
        == 2
    )
    missing = tmp_path / "none.sql"
    assert (
        run(
            "shadow", "--policy", str(active), "--candidate", str(candidate), str(missing)
        ).returncode
        == 2
    )
