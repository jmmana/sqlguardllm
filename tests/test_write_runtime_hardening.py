"""Hardening tests: tampered ledger, columns, owner, atomicity, ledger file safety."""

from __future__ import annotations

import json
import os
import sqlite3
import stat
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from sqlguardllm import Guard, Policy, ViolationCode
from sqlguardllm.ledger import APPLIED, APPLYING, KEY_ENV, Ledger, LedgerError
from sqlguardllm.write_runtime import WriteRefused, WriteRuntime

_TAMPER_FIELDS = {"sql", "original_sql", "before", "after", "key_columns", "operation"}
_TAMPER_FIELDS |= {"table_name", "owner", "status"}


def tamper(ledger: Ledger, change_id: str, **fields: str) -> None:
    """Edit raw columns of a ledger record directly in the SQLite file (test helper)."""
    conn = sqlite3.connect(str(ledger.path))
    try:
        with conn:
            for name, value in fields.items():
                assert name in _TAMPER_FIELDS
                conn.execute(
                    f"UPDATE changes SET {name} = ? WHERE change_id = ?", (value, change_id)
                )
    finally:
        conn.close()


def build(
    tmp_path: Path, tables: dict[str, Any] | None = None
) -> tuple[WriteRuntime, Engine, Ledger]:
    engine = create_engine(f"sqlite:///{tmp_path / 'db.sqlite'}")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE orders (id INTEGER PRIMARY KEY, status TEXT, secret TEXT)"))
        conn.execute(text("CREATE TABLE payroll (id INTEGER PRIMARY KEY, amount INTEGER)"))
        conn.execute(text("INSERT INTO orders VALUES (1,'new','s1'),(2,'new','s2')"))
        conn.execute(text("INSERT INTO payroll VALUES (1, 100)"))
    policy = Policy(
        dialect="sqlite",
        tables={"orders", "payroll"},
        hidden_columns={"orders.secret"},
        writes={
            "tables": tables or {"orders": {"update": ["status"], "delete": True, "insert": True}},
            "max_rows": 5,
        },
    )
    ledger = Ledger(tmp_path / "ledger" / "l.sqlite")
    return WriteRuntime(Guard(policy), engine, ledger), engine, ledger


def codes(err: pytest.ExceptionInfo[WriteRefused]) -> set[ViolationCode]:
    return {v.code for v in err.value.violations}


def test_tampered_ledger_cannot_write_other_columns(tmp_path: Path) -> None:
    runtime, engine, ledger = build(tmp_path)
    proposal = runtime.propose("UPDATE orders SET status = 'x' WHERE id = 1")
    runtime.apply(proposal.change_id, True)
    tamper(
        ledger,
        proposal.change_id,
        before=json.dumps([{"id": 1, "secret": "pwned"}]),
        after=json.dumps([{"id": 1, "status": "x"}]),
    )
    with pytest.raises(WriteRefused) as err:
        runtime.undo(proposal.change_id, force=True)
    assert ViolationCode.WRITE_NOT_ALLOWED in codes(err)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT secret FROM orders WHERE id = 1")).scalar() == "s1"


def test_tampered_ledger_cannot_write_other_table(tmp_path: Path) -> None:
    runtime, engine, ledger = build(tmp_path)
    proposal = runtime.propose("DELETE FROM orders WHERE id = 2")
    runtime.apply(proposal.change_id, True)
    tamper(
        ledger,
        proposal.change_id,
        sql="DELETE FROM payroll WHERE id = 1",
        original_sql="DELETE FROM payroll WHERE id = 1",
    )
    with pytest.raises(WriteRefused) as err:
        runtime.undo(proposal.change_id)
    assert ViolationCode.WRITE_NOT_ALLOWED in codes(err)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM payroll")).scalar() == 1


def test_tampered_key_columns_refused(tmp_path: Path) -> None:
    runtime, _, ledger = build(tmp_path)
    proposal = runtime.propose("UPDATE orders SET status = 'x' WHERE id = 1")
    runtime.apply(proposal.change_id, True)
    tamper(ledger, proposal.change_id, key_columns=json.dumps(["status"]))
    with pytest.raises(WriteRefused) as err:
        runtime.undo(proposal.change_id, force=True)
    assert ViolationCode.WRITE_NOT_ALLOWED in codes(err)


def test_update_snapshot_excludes_hidden_columns(tmp_path: Path) -> None:
    runtime, _, ledger = build(tmp_path)
    proposal = runtime.propose("UPDATE orders SET status = 'x' WHERE id = 1")
    runtime.apply(proposal.change_id, True)
    record = ledger.get(proposal.change_id)
    assert record is not None
    assert all(set(r) == {"id", "status"} for r in record.before)


def test_force_undo_still_checks_policy(tmp_path: Path) -> None:
    runtime, engine, _ = build(tmp_path)
    proposal = runtime.propose("UPDATE orders SET status = 'x' WHERE id = 1")
    runtime.apply(proposal.change_id, True)
    policy = Policy(
        dialect="sqlite",
        tables={"orders", "payroll"},
        writes={"tables": {"payroll": {"update": ["amount"]}}, "max_rows": 5},
    )
    strict = WriteRuntime(Guard(policy), engine, runtime.ledger)
    with pytest.raises(WriteRefused) as err:
        strict.undo(proposal.change_id, force=True)
    assert ViolationCode.WRITE_NOT_ALLOWED in codes(err)


def test_propose_does_not_execute_write(tmp_path: Path) -> None:
    runtime, engine, _ = build(tmp_path)
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE audit (n INTEGER)"))
        conn.execute(
            text("CREATE TRIGGER t AFTER UPDATE ON orders BEGIN INSERT INTO audit VALUES (1); END")
        )
    runtime.propose("UPDATE orders SET status = 'x' WHERE id = 1")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM audit")).scalar() == 0


def test_owner_binding(tmp_path: Path) -> None:
    runtime, engine, _ = build(tmp_path)
    proposal = runtime.propose("UPDATE orders SET status = 'x' WHERE id = 1", owner="alice")
    with pytest.raises(WriteRefused) as err:
        runtime.apply(proposal.change_id, True, owner="bob")
    assert ViolationCode.WRITE_NOT_ALLOWED in codes(err)
    runtime.apply(proposal.change_id, True, owner="alice")
    with pytest.raises(WriteRefused):
        runtime.undo(proposal.change_id, owner="bob")
    runtime.undo(proposal.change_id, owner="alice")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT status FROM orders WHERE id = 1")).scalar() == "new"


def test_second_apply_refused(tmp_path: Path) -> None:
    runtime, _, _ = build(tmp_path)
    proposal = runtime.propose("UPDATE orders SET status = 'x' WHERE id = 1")
    runtime.apply(proposal.change_id, True)
    with pytest.raises(WriteRefused) as err:
        runtime.apply(proposal.change_id, True)
    assert ViolationCode.WRITE_NOT_ALLOWED in codes(err)


def test_crashed_applying_is_refused(tmp_path: Path) -> None:
    runtime, _, ledger = build(tmp_path)
    proposal = runtime.propose("UPDATE orders SET status = 'x' WHERE id = 1")
    assert ledger.claim(proposal.change_id, "proposed", APPLYING)
    with pytest.raises(WriteRefused) as err:
        runtime.apply(proposal.change_id, True)
    assert "applying" in str(err.value)
    with pytest.raises(WriteRefused):
        runtime.undo(proposal.change_id)


def test_pk_set_mismatch_refused(tmp_path: Path) -> None:
    runtime, engine, _ = build(tmp_path)
    proposal = runtime.propose("UPDATE orders SET status = 'x' WHERE status = 'new'")
    with engine.begin() as conn:
        conn.execute(text("UPDATE orders SET status = 'other' WHERE id = 1"))
        conn.execute(text("INSERT INTO orders VALUES (3, 'new', 's3')"))
    with pytest.raises(WriteRefused) as err:
        runtime.apply(proposal.change_id, True)
    assert ViolationCode.WRITE_NOT_ALLOWED in codes(err)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT status FROM orders WHERE id = 2")).scalar() == "new"


def test_max_rows_enforced_inside_apply(tmp_path: Path) -> None:
    runtime, engine, _ = build(tmp_path)
    proposal = runtime.propose("UPDATE orders SET status = 'x' WHERE status = 'new'")
    with engine.begin() as conn:
        for i in range(3, 12):
            conn.execute(text(f"INSERT INTO orders VALUES ({i}, 'new', 's')"))
    with pytest.raises(WriteRefused) as err:
        runtime.apply(proposal.change_id, True)
    assert ViolationCode.TOO_MANY_ROWS in codes(err)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM orders WHERE status='x'")).scalar() == 0


def test_failed_apply_can_be_retried_state(tmp_path: Path) -> None:
    runtime, engine, ledger = build(tmp_path)
    proposal = runtime.propose("UPDATE orders SET status = 'x' WHERE status = 'new'")
    with engine.begin() as conn:
        conn.execute(text("UPDATE orders SET status = 'z' WHERE id = 1"))
    with pytest.raises(WriteRefused):
        runtime.apply(proposal.change_id, True)
    record = ledger.get(proposal.change_id)
    assert record is not None and record.status == "proposed"


def test_ledger_refuses_symlink(tmp_path: Path) -> None:
    target = tmp_path / "real.sqlite"
    target.write_bytes(b"")
    os.chmod(target, 0o600)
    link = tmp_path / "link.sqlite"
    link.symlink_to(target)
    with pytest.raises(LedgerError):
        Ledger(link)


def test_ledger_refuses_world_readable(tmp_path: Path) -> None:
    path = tmp_path / "open.sqlite"
    path.write_bytes(b"")
    os.chmod(path, 0o644)
    with pytest.raises(LedgerError):
        Ledger(path)


def test_ledger_creates_private_file_and_dir(tmp_path: Path) -> None:
    ledger = Ledger(tmp_path / "newdir" / "l.sqlite")
    assert stat.S_IMODE(os.stat(ledger.path).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(ledger.path.parent).st_mode) == 0o700
    ledger.add_proposal(operation="update", table_name="t", sql="x")
    for sidecar in ledger.path.parent.iterdir():
        assert stat.S_IMODE(os.stat(sidecar).st_mode) & 0o077 == 0


def test_applied_status_constant() -> None:
    assert APPLIED == "applied"


def test_tampered_before_after_table_refuse_apply_and_undo(tmp_path: Path) -> None:
    runtime, engine, ledger = build(tmp_path)
    proposal = runtime.propose("UPDATE orders SET status = 'x' WHERE id = 1")
    tamper(ledger, proposal.change_id, table_name="payroll")
    with pytest.raises(WriteRefused) as err:
        runtime.apply(proposal.change_id, True)
    assert ViolationCode.WRITE_NOT_ALLOWED in codes(err)
    assert "modified" in str(err.value)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT status FROM orders WHERE id = 1")).scalar() == "new"

    other = runtime.propose("UPDATE orders SET status = 'y' WHERE id = 2")
    runtime.apply(other.change_id, True)
    tamper(ledger, other.change_id, before=json.dumps([{"id": 2, "status": "evil"}]))
    with pytest.raises(WriteRefused) as undo_err:
        runtime.undo(other.change_id, force=True)
    assert ViolationCode.WRITE_NOT_ALLOWED in codes(undo_err)
    assert "modified" in str(undo_err.value)

    third = runtime.propose("DELETE FROM orders WHERE id = 1")
    runtime.apply(third.change_id, True)
    tamper(ledger, third.change_id, after=json.dumps([{"id": 1}]))
    with pytest.raises(WriteRefused) as third_err:
        runtime.undo(third.change_id, force=True)
    assert "modified" in str(third_err.value)


def test_unsigned_legacy_record_is_refused(tmp_path: Path) -> None:
    runtime, _, ledger = build(tmp_path)
    proposal = runtime.propose("UPDATE orders SET status = 'x' WHERE id = 1")
    tamper_conn = sqlite3.connect(str(ledger.path))
    try:
        with tamper_conn:
            tamper_conn.execute("UPDATE changes SET signature = ''")
    finally:
        tamper_conn.close()
    with pytest.raises(WriteRefused):
        runtime.apply(proposal.change_id, True)


def test_legitimate_updates_resign(tmp_path: Path) -> None:
    runtime, _, ledger = build(tmp_path)
    proposal = runtime.propose("UPDATE orders SET status = 'x' WHERE id = 1")
    runtime.apply(proposal.change_id, True)
    record = ledger.get(proposal.change_id)
    assert record is not None and record.status == "applied"
    runtime.undo(proposal.change_id)
    final = ledger.get(proposal.change_id)
    assert final is not None and final.status == "undone"


def test_owner_checked_in_both_directions(tmp_path: Path) -> None:
    runtime, _, _ = build(tmp_path)
    owned = runtime.propose("UPDATE orders SET status = 'x' WHERE id = 1", owner="alice")
    with pytest.raises(WriteRefused) as err:
        runtime.apply(owned.change_id, True)  # owner missing
    assert ViolationCode.WRITE_NOT_ALLOWED in codes(err)
    runtime.apply(owned.change_id, True, owner="alice")

    free = runtime.propose("UPDATE orders SET status = 'y' WHERE id = 2")
    with pytest.raises(WriteRefused) as err2:
        runtime.apply(free.change_id, True, owner="mallory")  # record has no owner
    assert ViolationCode.WRITE_NOT_ALLOWED in codes(err2)
    runtime.apply(free.change_id, True)


def test_undo_update_with_only_key_columns_refused(tmp_path: Path) -> None:
    runtime, engine, ledger = build(tmp_path)
    proposal = runtime.propose("UPDATE orders SET status = 'x' WHERE id = 1")
    runtime.apply(proposal.change_id, True)
    # Re-sign a record whose images carry only the primary key, through the ledger itself.
    ledger.save_images(proposal.change_id, [{"id": 1}], [{"id": 1}], ["id"])
    with pytest.raises(WriteRefused) as err:
        runtime.undo(proposal.change_id, force=True)
    assert ViolationCode.WRITE_NOT_ALLOWED in codes(err)
    assert "only key columns" in str(err.value)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT status FROM orders WHERE id = 1")).scalar() == "x"


def test_key_file_created_private(tmp_path: Path) -> None:
    ledger = Ledger(tmp_path / "keys" / "l.sqlite")
    key_path = Path(str(ledger.path) + ".key")
    assert key_path.exists()
    assert stat.S_IMODE(os.stat(key_path).st_mode) == 0o600
    assert len(key_path.read_bytes()) == 32
    again = Ledger(tmp_path / "keys" / "l.sqlite")
    cid = ledger.add_proposal(operation="update", table_name="t", sql="x")
    assert again.get(cid) is not None  # the same key file is reused


def test_key_file_refuses_symlink_and_open_mode(tmp_path: Path) -> None:
    path = tmp_path / "a" / "l.sqlite"
    Ledger(path)
    key_path = Path(str(path) + ".key")
    os.chmod(key_path, 0o644)
    with pytest.raises(LedgerError):
        Ledger(path)
    os.chmod(key_path, 0o600)
    real = tmp_path / "real.key"
    real.write_bytes(b"0" * 32)
    os.chmod(real, 0o600)
    key_path.unlink()
    key_path.symlink_to(real)
    with pytest.raises(LedgerError):
        Ledger(path)


def test_env_key_used_and_no_key_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(KEY_ENV, "ab" * 32)
    ledger = Ledger(tmp_path / "env" / "l.sqlite")
    assert not Path(str(ledger.path) + ".key").exists()
    cid = ledger.add_proposal(operation="update", table_name="t", sql="x")
    assert ledger.get(cid) is not None
    monkeypatch.setenv(KEY_ENV, "cd" * 32)
    other = Ledger(ledger.path)
    with pytest.raises(WriteRefused):
        other.get(cid)


def test_bad_env_key_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(KEY_ENV, "not-hex")
    with pytest.raises(LedgerError):
        Ledger(tmp_path / "bad" / "l.sqlite")
    monkeypatch.setenv(KEY_ENV, "abcd")
    with pytest.raises(LedgerError):
        Ledger(tmp_path / "bad2" / "l.sqlite")
