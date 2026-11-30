"""The change ledger: before and after images of controlled writes.

SENSITIVE: the ``sql``, ``before`` and ``after`` columns hold real row data (the values that
were changed or deleted). The ledger file is created with mode 0600 (its directory 0700 when
created here); keep it that way, apply a retention period with :meth:`Ledger.purge`, and
never log or print its contents. Nothing in this module logs.

Every record carries an HMAC-SHA256 signature over its security-relevant fields. The key is
32 random bytes in ``<ledger path>.key`` (0600) or, when set, the hex value of the
``SQLGUARD_LEDGER_KEY`` environment variable (then no key file is written). A record whose
signature does not verify is refused before any use.
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import stat
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from sqlguardllm.result import ViolationCode
from sqlguardllm.write_errors import WriteRefused, refuse

KEY_ENV = "SQLGUARD_LEDGER_KEY"
_KEY_BYTES = 32

PROPOSED = "proposed"
APPLYING = "applying"
APPLIED = "applied"
UNDOING = "undoing"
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
    rows_affected INTEGER NOT NULL DEFAULT 0,
    owner TEXT,
    pk_set TEXT NOT NULL DEFAULT '[]',
    signature TEXT NOT NULL DEFAULT ''
)
"""
_COLUMNS = (
    "change_id, created_at, operation, table_name, sql, key_columns, before, after, status, "
    "original_sql, rows_affected, owner, pk_set, signature"
)


class LedgerError(Exception):
    """The ledger file is not safe to use."""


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
    owner: str | None
    pk_set: list[list[Any]]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _canonical(record: ChangeRecord) -> bytes:
    payload = {
        "change_id": record.change_id,
        "operation": record.operation,
        "table_name": record.table_name,
        "sql": record.original_sql,
        "rewritten_sql": record.sql,
        "key_columns": record.key_columns,
        "before": record.before,
        "after": record.after,
        "owner": record.owner,
        "status": record.status,
    }
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return text.encode("utf-8")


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
            os.chmod(self.path.parent, 0o700)
        old_umask = os.umask(0o077)
        try:
            self._prepare_file()
            self._key = self._load_key()
            with self._connect() as conn:
                conn.execute(_SCHEMA)
                columns = {row[1] for row in conn.execute("PRAGMA table_info(changes)")}
                if "signature" not in columns:
                    conn.execute(
                        "ALTER TABLE changes ADD COLUMN signature TEXT NOT NULL DEFAULT ''"
                    )
        finally:
            os.umask(old_umask)

    def _load_key(self) -> bytes:
        env = os.environ.get(KEY_ENV)
        if env:
            try:
                key = bytes.fromhex(env.strip())
            except ValueError as exc:
                raise LedgerError(f"{KEY_ENV} must be hex") from exc
            if len(key) != _KEY_BYTES:
                raise LedgerError(f"{KEY_ENV} must hold {_KEY_BYTES} bytes")
            return key
        key_path = Path(str(self.path) + ".key")
        if os.path.lexists(key_path):
            info = os.lstat(key_path)
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
                raise LedgerError("the ledger key path must be a regular file, not a link")
            if info.st_mode & 0o077:
                raise LedgerError("the ledger key file must not be group or world accessible")
            stored = key_path.read_bytes()
            if len(stored) != _KEY_BYTES:
                raise LedgerError("the ledger key file is not valid")
            return stored
        flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(str(key_path), flags, 0o600)
        key = secrets.token_bytes(_KEY_BYTES)
        try:
            os.write(fd, key)
        finally:
            os.close(fd)
        return key

    def _sign(self, record: ChangeRecord) -> str:
        return hmac.new(self._key, _canonical(record), hashlib.sha256).hexdigest()

    def _verify(self, record: ChangeRecord, signature: str) -> None:
        if not hmac.compare_digest(self._sign(record), signature):
            raise refuse(ViolationCode.WRITE_NOT_ALLOWED, "ledger record was modified")

    def _prepare_file(self) -> None:
        if os.path.lexists(self.path):
            info = os.lstat(self.path)
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
                raise LedgerError("the ledger path must be a regular file, not a link")
            if info.st_mode & 0o077:
                raise LedgerError("the ledger file must not be group or world accessible")
            return
        flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(str(self.path), flags, 0o600)
        os.close(fd)

    @contextlib.contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.path))
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _load(self, row: tuple[Any, ...]) -> ChangeRecord:
        try:
            record = ChangeRecord(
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
                owner=row[11],
                pk_set=json.loads(row[12]),
            )
        except (ValueError, TypeError) as exc:
            raise refuse(ViolationCode.WRITE_NOT_ALLOWED, "ledger record was modified") from exc
        self._verify(record, str(row[13]))
        return record

    def _select_row(self, conn: sqlite3.Connection, change_id: str) -> tuple[Any, ...] | None:
        row = conn.execute(
            f"SELECT {_COLUMNS} FROM changes WHERE change_id = ?", (change_id,)
        ).fetchone()
        return tuple(row) if row is not None else None

    def _resign(
        self,
        conn: sqlite3.Connection,
        change_id: str,
        *,
        status: str | None = None,
        before: list[dict[str, Any]] | None = None,
        after: list[dict[str, Any]] | None = None,
        key_columns: list[str] | None = None,
    ) -> None:
        """Verify the stored record, apply the updates and store a fresh signature."""
        row = self._select_row(conn, change_id)
        if row is None:
            return
        record = self._load(row)
        updated = ChangeRecord(
            change_id=record.change_id,
            created_at=record.created_at,
            operation=record.operation,
            table_name=record.table_name,
            sql=record.sql,
            key_columns=record.key_columns if key_columns is None else key_columns,
            before=record.before if before is None else before,
            after=record.after if after is None else after,
            status=record.status if status is None else status,
            original_sql=record.original_sql,
            rows_affected=record.rows_affected,
            owner=record.owner,
            pk_set=record.pk_set,
        )
        conn.execute(
            "UPDATE changes SET status = ?, before = ?, after = ?, key_columns = ?, "
            "signature = ? WHERE change_id = ?",
            (
                updated.status,
                json.dumps(updated.before, default=str),
                json.dumps(updated.after, default=str),
                json.dumps(updated.key_columns),
                self._sign(updated),
                change_id,
            ),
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
        owner: str | None = None,
        pk_set: list[list[Any]] | None = None,
    ) -> str:
        """Store a proposal (status ``proposed``) and return its change id."""
        change_id = secrets.token_urlsafe(12)
        created = _now()
        record = ChangeRecord(
            change_id=change_id,
            created_at=created,
            operation=operation,
            table_name=table_name,
            sql=sql,
            key_columns=key_columns or [],
            before=[],
            after=[],
            status=PROPOSED,
            original_sql=original_sql,
            rows_affected=rows_affected,
            owner=owner,
            pk_set=pk_set or [],
        )
        placeholders = ", ".join("?" for _ in _COLUMNS.split(","))
        with self._connect() as conn:
            conn.execute(
                f"INSERT INTO changes ({_COLUMNS}) VALUES ({placeholders})",
                (
                    change_id,
                    created.isoformat(),
                    operation,
                    table_name,
                    sql,
                    json.dumps(record.key_columns),
                    "[]",
                    "[]",
                    PROPOSED,
                    original_sql,
                    rows_affected,
                    owner,
                    json.dumps(record.pk_set, default=str),
                    self._sign(record),
                ),
            )
        return change_id

    def get(self, change_id: str) -> ChangeRecord | None:
        """Return the verified record, or ``None`` when unknown.

        Raises:
            WriteRefused: When the stored record's signature does not verify.
        """
        with self._connect() as conn:
            row = self._select_row(conn, change_id)
        return self._load(row) if row is not None else None

    def claim(self, change_id: str, from_status: str, to_status: str) -> bool:
        """Atomically move a change from ``from_status`` to ``to_status``."""
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = self._select_row(conn, change_id)
            if row is None:
                return False
            record = self._load(row)  # refuse a modified record
            if record.status != from_status:
                return False
            self._resign(conn, change_id, status=to_status)
            return True

    def release(self, change_id: str, from_status: str, to_status: str) -> None:
        """Move a change back after a refused or failed (rolled back) attempt."""
        self.claim(change_id, from_status, to_status)

    def save_images(
        self,
        change_id: str,
        before: list[dict[str, Any]],
        after: list[dict[str, Any]],
        key_columns: list[str],
    ) -> None:
        """Persist the images while the change is being applied."""
        with self._connect() as conn:
            self._resign(conn, change_id, before=before, after=after, key_columns=key_columns)

    def mark_applied(
        self,
        change_id: str,
        before: list[dict[str, Any]],
        after: list[dict[str, Any]],
        key_columns: list[str] | None = None,
    ) -> None:
        """Store the images and set the status to ``applied``."""
        with self._connect() as conn:
            self._resign(
                conn,
                change_id,
                status=APPLIED,
                before=before,
                after=after,
                key_columns=key_columns,
            )

    def mark_undone(self, change_id: str) -> None:
        """Set the status to ``undone``."""
        with self._connect() as conn:
            self._resign(conn, change_id, status=UNDONE)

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


__all__ = [
    "APPLIED",
    "APPLYING",
    "KEY_ENV",
    "PROPOSED",
    "UNDOING",
    "UNDONE",
    "ChangeRecord",
    "Ledger",
    "LedgerError",
    "WriteRefused",
]
