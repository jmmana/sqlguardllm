"""Execution layer for controlled writes: propose (dry run), apply (approved) and undo.

Row values only ever travel as bound parameters; identifiers are quoted with SQLAlchemy.
The ledger holds row data, so nothing here logs it.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import sqlglot
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.engine import Connection, Engine
from sqlglot import exp

from sqlguardllm._names import norm
from sqlguardllm.guard import Guard
from sqlguardllm.ledger import APPLIED, PROPOSED, ChangeRecord, Ledger
from sqlguardllm.result import Violation, ViolationCode

_MESSAGES = {
    ViolationCode.TOO_MANY_ROWS: "the write would change more rows than allowed",
    ViolationCode.WRITE_NOT_ALLOWED: "the write is not allowed",
}


class WriteRefused(Exception):
    """The write was refused. ``violations`` carry stable codes."""

    def __init__(self, violations: Sequence[Violation]) -> None:
        self.violations = tuple(violations)
        super().__init__("; ".join(v.message for v in self.violations) or "write refused")


def _refuse(code: ViolationCode, detail: str = "") -> WriteRefused:
    return WriteRefused((Violation(code, _MESSAGES.get(code, code.value), detail),))


@dataclass(frozen=True)
class Proposal:
    """A dry-run result: what the write would do, with hidden columns left out."""

    change_id: str
    operation: str
    table: str
    rows_affected: int
    preview_before: list[dict[str, Any]]
    preview_after: list[dict[str, Any]]
    max_rows: int


@dataclass(frozen=True)
class AppliedChange:
    """A committed write."""

    change_id: str
    operation: str
    table: str
    rows_affected: int


@dataclass(frozen=True)
class _Target:
    operation: str
    table: str
    table_sql: exp.Table
    where: exp.Expression | None


class WriteRuntime:
    """Propose, apply and undo controlled writes against one engine.

    Args:
        guard: A Guard whose policy has ``writes``.
        engine: SQLAlchemy engine (use a separate credential for writes).
        ledger: Where proposals and before/after images are kept.
        context: Values for row-filter placeholders.
        ttl_seconds: How long a proposal can be applied.
    """

    def __init__(
        self,
        guard: Guard,
        engine: Engine,
        ledger: Ledger,
        context: Mapping[str, Any] | None = None,
        ttl_seconds: int = 900,
    ) -> None:
        self.guard = guard
        self.engine = engine
        self.ledger = ledger
        self.context = context
        self.ttl_seconds = ttl_seconds
        self._dialect = guard._compiled.dialect_name
        self._out_dialect = guard._compiled.output_dialect_name

    # -- helpers -----------------------------------------------------------------------------

    def _quote(self, name: str) -> str:
        return str(self.engine.dialect.identifier_preparer.quote(name))

    def _qualified(self, table: exp.Table) -> str:
        parts = [p for p in (table.args.get("db"), table.this) if p is not None]
        return ".".join(self._quote(str(p.name)) for p in parts)

    def _parse(self, rewritten: str) -> _Target:
        root = sqlglot.parse_one(rewritten, read=self._out_dialect)
        operation = type(root).__name__.lower()
        schema = root.this
        table = schema.this if isinstance(schema, exp.Schema) else schema
        if not isinstance(table, exp.Table):
            raise _refuse(ViolationCode.WRITE_NOT_ALLOWED, "unsupported target")
        where = root.args.get("where")
        return _Target(operation, str(table.name), table, where.this if where else None)

    def _hidden(self, table: str) -> frozenset[str]:
        compiled = self.guard._compiled
        hidden: set[str] = set()
        for key, columns in compiled.hidden.items():
            if key.name == norm(table, compiled.dialect):
                hidden |= set(columns)
        return frozenset(hidden)

    def _masked(self, table: str) -> frozenset[str]:
        compiled = self.guard._compiled
        masked: set[str] = set()
        for key, columns in compiled.masked.items():
            if key.name == norm(table, compiled.dialect):
                masked |= set(columns)
        return frozenset(masked)

    def _columns(self, conn: Connection, table: exp.Table) -> list[str]:
        schema = table.args.get("db")
        info = sa_inspect(conn).get_columns(
            str(table.name), schema=str(schema.name) if schema is not None else None
        )
        return [str(c["name"]) for c in info]

    def _pk(self, conn: Connection, table: exp.Table) -> list[str]:
        schema = table.args.get("db")
        pk = sa_inspect(conn).get_pk_constraint(
            str(table.name), schema=str(schema.name) if schema is not None else None
        )
        return [str(c) for c in pk.get("constrained_columns") or []]

    def _select(
        self, conn: Connection, target: _Target, columns: Sequence[str]
    ) -> list[dict[str, Any]]:
        cols = ", ".join(self._quote(c) for c in columns)
        sql = f"SELECT {cols} FROM {self._qualified(target.table_sql)}"
        if target.where is not None:
            sql += " WHERE " + target.where.sql(dialect=self._out_dialect)
        rows = conn.exec_driver_sql(sql).fetchall()
        return [dict(zip(columns, row, strict=True)) for row in rows]

    def _by_pk(
        self,
        conn: Connection,
        table: exp.Table,
        columns: Sequence[str],
        pk: Sequence[str],
        keys: Sequence[Mapping[str, Any]],
    ) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        cols = ", ".join(self._quote(c) for c in columns)
        cond = " AND ".join(f"{self._quote(k)} = ?" for k in pk)
        sql = f"SELECT {cols} FROM {self._qualified(table)} WHERE {cond}"
        for key in keys:
            row = conn.exec_driver_sql(sql, tuple(key[k] for k in pk)).fetchone()
            if row is not None:
                found.append(dict(zip(columns, row, strict=True)))
        return found

    def _visible(self, table: str, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        hidden = self._hidden(table)
        masked = self._masked(table)
        return [
            {
                k: ("***" if k.lower() in masked else v)
                for k, v in r.items()
                if k.lower() not in hidden
            }
            for r in rows
        ]

    def _check(self, sql: str) -> tuple[str, str, int]:
        result = self.guard.check_write(sql, self.context)
        if not result.ok or result.sql is None or result.operation is None:
            raise WriteRefused(result.violations)
        return result.sql, result.operation, result.max_rows or 0

    # -- propose -----------------------------------------------------------------------------

    def propose(self, sql: str) -> Proposal:
        """Dry-run ``sql`` in a transaction that is always rolled back."""
        rewritten, operation, max_rows = self._check(sql)
        target = self._parse(rewritten)
        before: list[dict[str, Any]] = []
        with self.engine.connect() as conn:
            trans = conn.begin()
            try:
                if operation != "insert":
                    columns = self._columns(conn, target.table_sql)
                    before = self._select(conn, target, columns)
                cursor = conn.exec_driver_sql(rewritten)
                rows = int(cursor.rowcount)
            finally:
                trans.rollback()
        if rows > max_rows:
            raise _refuse(ViolationCode.TOO_MANY_ROWS, str(rows))
        change_id = self.ledger.add_proposal(
            operation=operation,
            table_name=target.table,
            sql=rewritten,
            original_sql=sql,
            rows_affected=rows,
        )
        return Proposal(
            change_id=change_id,
            operation=operation,
            table=target.table,
            rows_affected=rows,
            preview_before=self._visible(target.table, before),
            preview_after=[],
            max_rows=max_rows,
        )

    # -- apply -------------------------------------------------------------------------------

    def _load(self, change_id: str, status: str) -> ChangeRecord:
        record = self.ledger.get(change_id)
        if record is None or record.status != status:
            raise _refuse(ViolationCode.WRITE_NOT_ALLOWED, "unknown change or wrong state")
        return record

    def apply(self, change_id: str, approved: bool) -> AppliedChange:
        """Apply a proposal. ``approved`` must be exactly ``True``."""
        if approved is not True:
            raise _refuse(ViolationCode.WRITE_NOT_ALLOWED, "approval required")
        record = self._load(change_id, PROPOSED)
        age = (dt.datetime.now(dt.timezone.utc) - record.created_at).total_seconds()
        if age > self.ttl_seconds:
            raise _refuse(ViolationCode.WRITE_NOT_ALLOWED, "proposal expired")
        rewritten, operation, max_rows = self._check(record.original_sql)
        if rewritten != record.sql:
            raise _refuse(ViolationCode.WRITE_NOT_ALLOWED, "the policy changed since the proposal")
        target = self._parse(rewritten)
        before: list[dict[str, Any]] = []
        after: list[dict[str, Any]] = []
        pk: list[str] = []
        with self.engine.connect() as conn:
            trans = conn.begin()
            try:
                columns = self._columns(conn, target.table_sql)
                pk = self._pk(conn, target.table_sql)
                if operation in ("update", "delete"):
                    if not pk:
                        raise _refuse(ViolationCode.WRITE_NOT_ALLOWED, "table has no primary key")
                    before = self._select(conn, target, columns)
                rows = int(conn.exec_driver_sql(rewritten).rowcount)
                if rows > max_rows:
                    raise _refuse(ViolationCode.TOO_MANY_ROWS, str(rows))
                if rows != record.rows_affected:
                    raise _refuse(ViolationCode.WRITE_NOT_ALLOWED, "row count changed")
                if operation == "update":
                    after = self._by_pk(conn, target.table_sql, columns, pk, before)
                trans.commit()
            except BaseException:
                trans.rollback()
                raise
        self.ledger.mark_applied(change_id, before, after, pk)
        return AppliedChange(change_id, operation, target.table, rows)

    # -- undo --------------------------------------------------------------------------------

    def undo(self, change_id: str, force: bool = False) -> None:
        """Restore the before-images of an applied UPDATE or DELETE."""
        record = self._load(change_id, APPLIED)
        if record.operation not in ("update", "delete"):
            raise _refuse(ViolationCode.WRITE_NOT_ALLOWED, "undo of INSERT is not supported yet")
        target = self._parse(record.sql)
        pk = record.key_columns
        with self.engine.connect() as conn:
            trans = conn.begin()
            try:
                columns = self._columns(conn, target.table_sql)
                current = self._by_pk(conn, target.table_sql, columns, pk, record.before)
                if record.operation == "update":
                    drift = _canon(current) != _canon(record.after)
                else:
                    drift = bool(current)
                if drift and not force:
                    raise _refuse(ViolationCode.WRITE_NOT_ALLOWED, "rows changed since the write")
                qualified = self._qualified(target.table_sql)
                for row in record.before:
                    if record.operation == "update":
                        others = [c for c in row if c not in pk]
                        if not others:
                            continue
                        sets = ", ".join(f"{self._quote(c)} = ?" for c in others)
                        cond = " AND ".join(f"{self._quote(k)} = ?" for k in pk)
                        conn.exec_driver_sql(
                            f"UPDATE {qualified} SET {sets} WHERE {cond}",
                            tuple(row[c] for c in others) + tuple(row[k] for k in pk),
                        )
                    else:
                        if force:
                            cond = " AND ".join(f"{self._quote(k)} = ?" for k in pk)
                            conn.exec_driver_sql(
                                f"DELETE FROM {qualified} WHERE {cond}",
                                tuple(row[k] for k in pk),
                            )
                        names = ", ".join(self._quote(c) for c in row)
                        marks = ", ".join("?" for _ in row)
                        conn.exec_driver_sql(
                            f"INSERT INTO {qualified} ({names}) VALUES ({marks})",
                            tuple(row.values()),
                        )
                trans.commit()
            except BaseException:
                trans.rollback()
                raise
        self.ledger.mark_undone(change_id)


def _canon(rows: Sequence[Mapping[str, Any]]) -> list[str]:
    return sorted(repr(sorted((str(k), repr(v)) for k, v in r.items())) for r in rows)
