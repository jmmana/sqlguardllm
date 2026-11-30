"""The change ledger: before and after images of controlled writes.

SENSITIVE: the ``sql``, ``before`` and ``after`` columns hold real row data (the values that
were changed or deleted). The ledger file is created with mode 0600 (its directory 0700 when
created here); keep it that way, apply a retention period with :meth:`Ledger.purge`, and
never log or print its contents. Nothing in this module logs.
"""

from __future__ import annotations

import json
import os
import secrets
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

PROPOSED = "proposed"
APPLIED = "applied"
UNDONE = "undone"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS changes (
    change_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    operation TEXT NOT NULL,
    table_name TEXT NOT NULL,
    sql TEXT NOT NULL,
    key_columns TEXT NOT NULL,
    before TEXT NOT NULL,
    after TEXT NOT NULL,
    status TEXT NOT NULL,
    original_sql TEXT NOT NULL DEFAULT '',
    rows_affected INTEGER NOT NULL DEFAULT 0
)
"""
_COLUMNS = (
    "change_id, created_at, operation, table_name, sql, key_columns, before, after, status, "
    "original_sql, rows_affected"
)


@dataclass(frozen=True)
class ChangeRecord:
    """One ledger row. Holds row data: treat it as sensitive."""

    change_id: str
    created_at: datetime
    operation: str
    table_name: str
    sql: str
    key_columns: list[str]
    before: list[dict[str, Any]]
    after: list[dict[str, Any]]
    status: str
    original_sql: str
    rows_affected: int


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Ledger:
    """SQLite-backed store of proposed, applied and undone changes.

    Args:
        path: The SQLite file. Created with permissions 0600.
        retention_days: Default age after which :meth:`purge` deletes rows.
    """

    def __init__(self, path: str | Path, retention_days: int = 30) -> None:
        self.path = Path(path)
        self.retention_days = retention_days
        if not self.path.parent.exists():
            self.path.parent.mkdir(parents=True, mode=0o700)
        if not self.path.exists():
            fd = os.open(str(self.path), os.O_CREAT | os.O_WRONLY, 0o600)
            os.close(fd)
        os.chmod(self.path, 0o600)
        with self._connect() as conn:
            conn.execute(_SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(str(self.path))

    @staticmethod
    def _record(row: tuple[Any, ...]) -> ChangeRecord:
        return ChangeRecord(
            change_id=row[0],
            created_at=datetime.fromisoformat(row[1]),
            operation=row[2],
            table_name=row[3],
            sql=row[4],
            key_columns=json.loads(row[5]),
            before=json.loads(row[6]),
            after=json.loads(row[7]),
            status=row[8],
            original_sql=row[9],
            rows_affected=row[10],
        )

    def add_proposal(
        self,
        *,
        operation: str,
        table_name: str,
        sql: str,
        original_sql: str = "",
        rows_affected: int = 0,
        key_columns: list[str] | None = None,
    ) -> str:
        """Store a proposal (status ``proposed``) and return its change id."""
        change_id = secrets.token_urlsafe(12)
        with self._connect() as conn:
            conn.execute(
                f"INSERT INTO changes ({_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    change_id,
                    _now().isoformat(),
                    operation,
                    table_name,
                    sql,
                    json.dumps(key_columns or []),
                    "[]",
                    "[]",
                    PROPOSED,
                    original_sql,
                    rows_affected,
                ),
            )
        return change_id

    def get(self, change_id: str) -> ChangeRecord | None:
        """Return the record, or ``None`` when unknown."""
        with self._connect() as conn:
            row = conn.execute(
                f"SELECT {_COLUMNS} FROM changes WHERE change_id = ?", (change_id,)
            ).fetchone()
        return self._record(row) if row is not None else None

    def mark_applied(
        self,
        change_id: str,
        before: list[dict[str, Any]],
        after: list[dict[str, Any]],
        key_columns: list[str] | None = None,
    ) -> None:
        """Store the images and set the status to ``applied``."""
        with self._connect() as conn:
            if key_columns is None:
                conn.execute(
                    "UPDATE changes SET before = ?, after = ?, status = ? WHERE change_id = ?",
                    (
                        json.dumps(before, default=str),
                        json.dumps(after, default=str),
                        APPLIED,
                        change_id,
                    ),
                )
            else:
                conn.execute(
                    "UPDATE changes SET before = ?, after = ?, status = ?, key_columns = ? "
                    "WHERE change_id = ?",
                    (
                        json.dumps(before, default=str),
                        json.dumps(after, default=str),
                        APPLIED,
                        json.dumps(key_columns),
                        change_id,
                    ),
                )

    def mark_undone(self, change_id: str) -> None:
        """Set the status to ``undone``."""
        with self._connect() as conn:
            conn.execute("UPDATE changes SET status = ? WHERE change_id = ?", (UNDONE, change_id))

    def purge(self, older_than_days: int | None = None) -> int:
        """Delete rows older than ``older_than_days`` (default: retention). Returns the count."""
        days = self.retention_days if older_than_days is None else older_than_days
        cutoff = (_now() - timedelta(days=days)).isoformat()
        with self._connect() as conn:
            cursor = conn.execute("DELETE FROM changes WHERE created_at < ?", (cutoff,))
            return cursor.rowcount

    def purge_all(self) -> int:
        """Delete every row. Returns the count."""
        with self._connect() as conn:
            cursor = conn.execute("DELETE FROM changes")
            return cursor.rowcount
