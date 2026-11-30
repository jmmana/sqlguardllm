"""WriteRuntime and Ledger on a SQLite file database."""

from __future__ import annotations

import logging
import os
import stat
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from sqlguardllm import Guard, Policy, ViolationCode
from sqlguardllm.ledger import Ledger
from sqlguardllm.write_runtime import WriteRefused, WriteRuntime


def make_engine(tmp_path: Path) -> Engine:
    engine = create_engine(f"sqlite:///{tmp_path / 'db.sqlite'}")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE orders (id INTEGER PRIMARY KEY, status TEXT, secret TEXT)"))
        conn.execute(text("CREATE TABLE nopk (a INTEGER, status TEXT)"))
        conn.execute(text("INSERT INTO orders VALUES (1,'new','s1'),(2,'new','s2'),(3,'old','s3')"))
        conn.execute(text("INSERT INTO nopk VALUES (1,'new')"))
    return engine


def make_runtime(tmp_path: Path, **kw: Any) -> tuple[WriteRuntime, Engine, Ledger]:
    engine = make_engine(tmp_path)
    max_rows = kw.pop("max_rows", 5)
    ttl = kw.pop("ttl_seconds", 900)
    policy = Policy(
        dialect="sqlite",
        tables={"orders", "nopk"},
        hidden_columns={"orders.secret"},
        writes={
            "tables": {
                "orders": {"update": ["status"], "delete": True, "insert": True},
                "nopk": {"update": ["status"]},
            },
            "max_rows": max_rows,
        },
    )
    ledger = Ledger(tmp_path / "ledger" / "l.sqlite")
    return WriteRuntime(Guard(policy), engine, ledger, ttl_seconds=ttl), engine, ledger


def rows(engine: Engine) -> list[tuple[Any, ...]]:
    with engine.connect() as conn:
        return [tuple(r) for r in conn.execute(text("SELECT * FROM orders ORDER BY id"))]


def test_propose_leaves_data_and_hides_columns(tmp_path: Path) -> None:
    runtime, engine, _ = make_runtime(tmp_path)
    before = rows(engine)
    proposal = runtime.propose("UPDATE orders SET status = 'x' WHERE status = 'new'")
    assert proposal.rows_affected == 2
    assert rows(engine) == before
    assert proposal.preview_before
    assert all("secret" not in r for r in proposal.preview_before)


def test_apply_requires_approval(tmp_path: Path) -> None:
    runtime, engine, _ = make_runtime(tmp_path)
    proposal = runtime.propose("UPDATE orders SET status = 'x' WHERE id = 1")
    with pytest.raises(WriteRefused) as err:
        runtime.apply(proposal.change_id, False)
    assert ViolationCode.WRITE_NOT_ALLOWED in {v.code for v in err.value.violations}
    assert rows(engine)[0][1] == "new"


def test_apply_then_undo_update(tmp_path: Path) -> None:
    runtime, engine, _ = make_runtime(tmp_path)
    original = rows(engine)
    proposal = runtime.propose("UPDATE orders SET status = 'x' WHERE status = 'new'")
    applied = runtime.apply(proposal.change_id, True)
    assert applied.rows_affected == 2
    assert [r[1] for r in rows(engine)] == ["x", "x", "old"]
    runtime.undo(proposal.change_id)
    assert rows(engine) == original


def test_apply_then_undo_delete(tmp_path: Path) -> None:
    runtime, engine, _ = make_runtime(tmp_path)
    original = rows(engine)
    proposal = runtime.propose("DELETE FROM orders WHERE id = 2")
    runtime.apply(proposal.change_id, True)
    assert len(rows(engine)) == 2
    runtime.undo(proposal.change_id)
    assert rows(engine) == original


def test_undo_drift_refused_then_forced(tmp_path: Path) -> None:
    runtime, engine, _ = make_runtime(tmp_path)
    proposal = runtime.propose("UPDATE orders SET status = 'x' WHERE id = 1")
    runtime.apply(proposal.change_id, True)
    with engine.begin() as conn:
        conn.execute(text("UPDATE orders SET status = 'zzz' WHERE id = 1"))
    with pytest.raises(WriteRefused) as err:
        runtime.undo(proposal.change_id)
    assert ViolationCode.WRITE_NOT_ALLOWED in {v.code for v in err.value.violations}
    runtime.undo(proposal.change_id, force=True)
    assert rows(engine)[0][1] == "new"


def test_row_count_mismatch_rolls_back(tmp_path: Path) -> None:
    runtime, engine, _ = make_runtime(tmp_path)
    proposal = runtime.propose("UPDATE orders SET status = 'x' WHERE status = 'new'")
    with engine.begin() as conn:
        conn.execute(text("UPDATE orders SET status = 'new' WHERE id = 3"))
    before = rows(engine)
    with pytest.raises(WriteRefused) as err:
        runtime.apply(proposal.change_id, True)
    assert {v.code for v in err.value.violations} == {ViolationCode.WRITE_NOT_ALLOWED}
    assert rows(engine) == before


def test_table_without_primary_key_refused(tmp_path: Path) -> None:
    runtime, _, _ = make_runtime(tmp_path)
    proposal = runtime.propose("UPDATE nopk SET status = 'x' WHERE a = 1")
    with pytest.raises(WriteRefused) as err:
        runtime.apply(proposal.change_id, True)
    assert ViolationCode.WRITE_NOT_ALLOWED in {v.code for v in err.value.violations}


def test_proposal_expiry(tmp_path: Path) -> None:
    runtime, engine, _ = make_runtime(tmp_path, ttl_seconds=-1)
    before = rows(engine)
    proposal = runtime.propose("UPDATE orders SET status = 'x' WHERE id = 1")
    with pytest.raises(WriteRefused):
        runtime.apply(proposal.change_id, True)
    assert rows(engine) == before


def test_rows_over_max_rows_refused(tmp_path: Path) -> None:
    runtime, _, _ = make_runtime(tmp_path, max_rows=1)
    with pytest.raises(WriteRefused) as err:
        runtime.propose("UPDATE orders SET status = 'x' WHERE status = 'new'")
    assert ViolationCode.TOO_MANY_ROWS in {v.code for v in err.value.violations}


def test_guard_refusal_is_a_write_refused(tmp_path: Path) -> None:
    runtime, _, _ = make_runtime(tmp_path)
    with pytest.raises(WriteRefused) as err:
        runtime.propose("UPDATE orders SET status = 'x'")
    assert ViolationCode.MISSING_WHERE in {v.code for v in err.value.violations}


def test_ledger_permissions_and_purge(tmp_path: Path) -> None:
    runtime, _, ledger = make_runtime(tmp_path)
    mode = stat.S_IMODE(os.stat(ledger.path).st_mode)
    assert mode == 0o600
    proposal = runtime.propose("UPDATE orders SET status = 'x' WHERE id = 1")
    assert ledger.purge() == 0
    assert ledger.get(proposal.change_id) is not None
    assert ledger.purge(older_than_days=-1) == 1
    assert ledger.get(proposal.change_id) is None
    runtime.propose("UPDATE orders SET status = 'x' WHERE id = 1")
    assert ledger.purge_all() == 1


def test_nothing_is_logged(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    runtime, _, _ = make_runtime(tmp_path)
    with caplog.at_level(logging.DEBUG):
        proposal = runtime.propose("UPDATE orders SET status = 'x' WHERE id = 1")
        runtime.apply(proposal.change_id, True)
        runtime.undo(proposal.change_id)
    assert not [r for r in caplog.records if "s1" in r.getMessage()]
