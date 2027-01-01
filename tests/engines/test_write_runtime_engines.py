"""propose, apply and undo of controlled writes on real engines (#170).

PostgreSQL, MySQL and SQL Server run when their URL is set (SQLGUARD_PG_URL, SQLGUARD_MYSQL_URL,
SQLGUARD_MSSQL_URL); CI sets them (.github/workflows/engines.yml). SQLite always runs. With
SQLGUARD_REQUIRE_ENGINES=1 a missing engine fails. SQL Server also gets a table with an enabled
trigger, the case where OUTPUT without INTO fails (error 334) and the SELECT snapshot does not.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

sa = pytest.importorskip("sqlalchemy")

from sqlguardllm import Guard, Policy  # noqa: E402
from sqlguardllm.ledger import Ledger  # noqa: E402
from sqlguardllm.write_runtime import WriteRefused, WriteRuntime  # noqa: E402

ENGINES = {
    "sqlite": ("sqlite", "sqlite://"),
    "postgres": ("postgres", os.environ.get("SQLGUARD_PG_URL")),
    "mysql": ("mysql", os.environ.get("SQLGUARD_MYSQL_URL")),
    "mariadb": ("mariadb", os.environ.get("SQLGUARD_MARIADB_URL")),
    "tsql": ("tsql", os.environ.get("SQLGUARD_MSSQL_URL")),
}
TABLE = "sg_orders"


@pytest.fixture(params=list(ENGINES))
def setup(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[tuple[str, Any, Any]]:
    dialect, url = ENGINES[request.param]
    if not url:
        if os.environ.get("SQLGUARD_REQUIRE_ENGINES") == "1":
            pytest.fail(f"{request.param}: URL not set")
        pytest.skip(f"{request.param}: URL not set")
    if request.param == "sqlite":
        url = f"sqlite:///{tmp_path / 'engine.sqlite'}"
    engine = sa.create_engine(url)
    with engine.begin() as conn:
        conn.execute(sa.text(f"DROP TABLE IF EXISTS {TABLE}"))
        conn.execute(
            sa.text(
                f"CREATE TABLE {TABLE} (id INT NOT NULL PRIMARY KEY, status VARCHAR(20), "
                "secret VARCHAR(20))"
            )
        )
        for row in ((1, "new", "s1"), (2, "new", "s2"), (3, "old", "s3")):
            conn.execute(
                sa.text(f"INSERT INTO {TABLE} VALUES (:i, :s, :t)"),
                {"i": row[0], "s": row[1], "t": row[2]},
            )
    policy = Policy(
        dialect=dialect,
        tables={TABLE},
        hidden_columns={f"{TABLE}.secret"},
        default_schema="dbo" if dialect == "tsql" else None,
        writes={
            "tables": {TABLE: {"update": ["status"], "delete": True}},
            "max_rows": 5,
        },
    )
    runtime = WriteRuntime(Guard(policy), engine, Ledger(tmp_path / "ledger" / "l.sqlite"))
    yield request.param, engine, runtime
    with engine.begin() as conn:
        conn.execute(sa.text(f"DROP TABLE IF EXISTS {TABLE}"))
    engine.dispose()


def rows(engine: Any) -> list[tuple[Any, ...]]:
    with engine.connect() as conn:
        return [tuple(r) for r in conn.execute(sa.text(f"SELECT * FROM {TABLE} ORDER BY id"))]


def test_propose_counts_and_leaves_the_data(setup: tuple[str, Any, Any]) -> None:
    _, engine, runtime = setup
    before = rows(engine)
    proposal = runtime.propose(f"UPDATE {TABLE} SET status = 'x' WHERE status = 'new'")
    assert proposal.rows_affected == 2
    assert rows(engine) == before
    assert "secret" not in str(proposal.preview_before)


def test_apply_then_undo_an_update(setup: tuple[str, Any, Any]) -> None:
    _, engine, runtime = setup
    original = rows(engine)
    proposal = runtime.propose(f"UPDATE {TABLE} SET status = 'x' WHERE status = 'new'")
    assert runtime.apply(proposal.change_id, True).rows_affected == 2
    assert [r[1] for r in rows(engine)] == ["x", "x", "old"]
    runtime.undo(proposal.change_id)
    assert rows(engine) == original


def test_apply_then_undo_a_delete(setup: tuple[str, Any, Any]) -> None:
    _, engine, runtime = setup
    original = rows(engine)
    proposal = runtime.propose(f"DELETE FROM {TABLE} WHERE id = 2")
    runtime.apply(proposal.change_id, True)
    assert [r[0] for r in rows(engine)] == [1, 3]
    runtime.undo(proposal.change_id)
    assert rows(engine) == original


def test_undo_refuses_when_the_rows_changed_since(setup: tuple[str, Any, Any]) -> None:
    _, engine, runtime = setup
    proposal = runtime.propose(f"UPDATE {TABLE} SET status = 'x' WHERE id = 1")
    runtime.apply(proposal.change_id, True)
    with engine.begin() as conn:
        conn.execute(sa.text(f"UPDATE {TABLE} SET status = 'other' WHERE id = 1"))
    with pytest.raises(WriteRefused):
        runtime.undo(proposal.change_id)
    assert rows(engine)[0][1] == "other"
    runtime.undo(proposal.change_id, force=True)
    assert rows(engine)[0][1] == "new"


def test_a_change_in_the_matching_rows_between_propose_and_apply_is_refused(
    setup: tuple[str, Any, Any],
) -> None:
    _, engine, runtime = setup
    proposal = runtime.propose(f"UPDATE {TABLE} SET status = 'x' WHERE status = 'new'")
    with engine.begin() as conn:
        conn.execute(sa.text(f"UPDATE {TABLE} SET status = 'new' WHERE id = 3"))
    before = rows(engine)
    with pytest.raises(WriteRefused):
        runtime.apply(proposal.change_id, True)
    assert rows(engine) == before  # rolled back, nothing changed


def test_a_table_with_an_enabled_trigger_works_on_sql_server(
    setup: tuple[str, Any, Any],
) -> None:
    name, engine, runtime = setup
    if name != "tsql":
        pytest.skip("SQL Server only")
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                f"CREATE TRIGGER trg_{TABLE} ON {TABLE} AFTER UPDATE AS "
                "BEGIN SET NOCOUNT ON; DECLARE @n int = 1; END"
            )
        )
    try:
        original = rows(engine)
        proposal = runtime.propose(f"UPDATE {TABLE} SET status = 'x' WHERE id = 1")
        runtime.apply(proposal.change_id, True)
        assert rows(engine)[0][1] == "x"
        runtime.undo(proposal.change_id)
        assert rows(engine) == original
    finally:
        with engine.begin() as conn:
            conn.execute(sa.text(f"DROP TRIGGER IF EXISTS trg_{TABLE}"))
