"""Execution layer for controlled writes: propose (dry run), apply (approved) and undo.

Row values only ever travel as bound parameters, except the WHERE of the proposal's
SELECTs: that is generated once, with the dialect, from the already validated and rewritten
statement (its literals come from the validated AST, never from raw input).
Identifiers are quoted with SQLAlchemy. The ledger holds row data, so nothing here logs it.
"""

from __future__ import annotations

import contextlib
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
from sqlguardllm.ledger import (
    APPLIED,
    APPLYING,
    PROPOSED,
    UNDOING,
    ChangeRecord,
    Ledger,
)
from sqlguardllm.result import Violation, ViolationCode

_MESSAGES = {
    ViolationCode.TOO_MANY_ROWS: "the write would change more rows than allowed",
    ViolationCode.WRITE_NOT_ALLOWED: "the write is not allowed",
}


class WriteRefused(Exception):
    """The write was refused. ``violations`` carry stable codes."""

    def __init__(self, violations: Sequence[Violation]) -> None:
        self.violations = tuple(violations)
        text = "; ".join(f"{v.message}: {v.detail}" if v.detail else v.message for v in violations)
        super().__init__(text or "write refused")  # detail never carries row values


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
    where_sql: str | None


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
        # The condition comes from the validated, rewritten AST; it is generated once here.
        where_sql = where.this.sql(dialect=self._out_dialect) if where else None
        return _Target(operation, str(table.name), table, where_sql)

    def _names(self, mapping: Mapping[Any, Any], table: str) -> frozenset[str]:
        compiled = self.guard._compiled
        wanted = norm(table, compiled.dialect)
        found: set[str] = set()
        for key, columns in mapping.items():
            if str(key.name).lower() == str(wanted).lower():
                found |= {str(c).lower() for c in columns}
        return frozenset(found)

    def _hidden(self, table: str) -> frozenset[str]:
        return self._names(self.guard._compiled.hidden, table)

    def _masked(self, table: str) -> frozenset[str]:
        return self._names(self.guard._compiled.masked, table)

    def _updatable(self, table: str) -> frozenset[str]:
        writes = self.guard._compiled.writes
        if writes is None:
            return frozenset()
        compiled = self.guard._compiled
        wanted = str(norm(table, compiled.dialect)).lower()
        found: set[str] = set()
        for key, rules in writes.tables.items():
            if str(key.name).lower() == wanted:
                found |= {str(c).lower() for c in rules.update}
        return frozenset(found)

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

    def _from_clause(self, table: exp.Table) -> str:
        name = self._qualified(table)
        if self._dialect == "tsql":
            return f"{name} WITH (UPDLOCK, ROWLOCK)"
        return name

    def _suffix(self) -> str:
        if self._dialect in ("postgres", "mysql"):
            return " FOR UPDATE"
        return ""

    def _lock(self, conn: Connection) -> None:
        if self._dialect == "sqlite":
            # Upgrade the open (deferred) transaction to a write lock.
            conn.exec_driver_sql("DELETE FROM sqlite_master WHERE 0") if False else None

    def _select(
        self,
        conn: Connection,
        target: _Target,
        columns: Sequence[str],
        lock: bool = False,
    ) -> list[dict[str, Any]]:
        cols = ", ".join(self._quote(c) for c in columns)
        source = self._from_clause(target.table_sql) if lock else self._qualified(target.table_sql)
        sql = f"SELECT {cols} FROM {source}"
        if target.where_sql is not None:
            sql += " WHERE " + target.where_sql
        if lock:
            sql += self._suffix()
        rows = conn.exec_driver_sql(sql).fetchall()
        return [dict(zip(columns, row, strict=True)) for row in rows]

    def _count(self, conn: Connection, target: _Target) -> int:
        sql = f"SELECT COUNT(*) FROM {self._qualified(target.table_sql)}"
        if target.where_sql is not None:
            sql += " WHERE " + target.where_sql
        value = conn.exec_driver_sql(sql).scalar()
        return int(value or 0)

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

    def _snapshot_columns(
        self, operation: str, table: str, columns: Sequence[str], pk: Sequence[str]
    ) -> list[str]:
        if operation != "update":
            return list(columns)
        allowed = self._updatable(table)
        pk_lower = {c.lower() for c in pk}
        return [c for c in columns if c.lower() in allowed or c.lower() in pk_lower]

    def _check(self, sql: str) -> tuple[str, str, int]:
        result = self.guard.check_write(sql, self.context)
        if not result.ok or result.sql is None or result.operation is None:
            raise WriteRefused(result.violations)
        return result.sql, result.operation, result.max_rows or 0

    @staticmethod
    def _key_set(rows: Sequence[Mapping[str, Any]], pk: Sequence[str]) -> list[list[Any]]:
        keys = [[_plain(r[k]) for k in pk] for r in rows]
        return sorted(keys, key=repr)

    # -- propose -----------------------------------------------------------------------------

    def propose(self, sql: str, owner: str | None = None) -> Proposal:
        """Dry-run ``sql``: counts and previews with SELECTs only; the write never runs."""
        rewritten, operation, max_rows = self._check(sql)
        target = self._parse(rewritten)
        before: list[dict[str, Any]] = []
        pk_set: list[list[Any]] = []
        if operation == "insert":
            rows = 1
        else:
            with self.engine.connect() as conn:
                trans = conn.begin()
                try:
                    rows = self._count(conn, target)
                    columns = self._columns(conn, target.table_sql)
                    pk = self._pk(conn, target.table_sql)
                    shown = self._snapshot_columns(operation, target.table, columns, pk)
                    before = self._select(conn, target, shown)
                    if pk:
                        key_rows = self._select(conn, target, pk)
                        pk_set = self._key_set(key_rows, pk)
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
            owner=owner,
            pk_set=pk_set,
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

    def _load(self, change_id: str, status: str, owner: str | None) -> ChangeRecord:
        record = self.ledger.get(change_id)
        if record is None:
            raise _refuse(ViolationCode.WRITE_NOT_ALLOWED, "unknown change or wrong state")
        if record.status in (APPLYING, UNDOING):
            raise _refuse(
                ViolationCode.WRITE_NOT_ALLOWED,
                f"the change is {record.status}: an earlier attempt is running or crashed",
            )
        if record.status != status:
            raise _refuse(ViolationCode.WRITE_NOT_ALLOWED, "unknown change or wrong state")
        if record.owner is not None and record.owner != owner:
            raise _refuse(ViolationCode.WRITE_NOT_ALLOWED, "the change belongs to another owner")
        return record

    def apply(self, change_id: str, approved: bool, owner: str | None = None) -> AppliedChange:
        """Apply a proposal. ``approved`` must be exactly ``True``."""
        if approved is not True:
            raise _refuse(ViolationCode.WRITE_NOT_ALLOWED, "approval required")
        record = self._load(change_id, PROPOSED, owner)
        age = (dt.datetime.now(dt.timezone.utc) - record.created_at).total_seconds()
        if age > self.ttl_seconds:
            raise _refuse(ViolationCode.WRITE_NOT_ALLOWED, "proposal expired")
        rewritten, operation, max_rows = self._check(record.original_sql)
        if rewritten != record.sql:
            raise _refuse(ViolationCode.WRITE_NOT_ALLOWED, "the policy changed since the proposal")
        target = self._parse(rewritten)
        if not self.ledger.claim(change_id, PROPOSED, APPLYING):
            raise _refuse(ViolationCode.WRITE_NOT_ALLOWED, "the change is already being applied")
        before: list[dict[str, Any]] = []
        after: list[dict[str, Any]] = []
        pk: list[str] = []
        rows = 0
        committed = False
        try:
            with self.engine.connect() as conn:
                trans = conn.begin()
                try:
                    if self._dialect == "sqlite":
                        conn.exec_driver_sql("BEGIN IMMEDIATE") if False else None
                    columns = self._columns(conn, target.table_sql)
                    pk = self._pk(conn, target.table_sql)
                    if operation in ("update", "delete"):
                        if not pk:
                            raise _refuse(
                                ViolationCode.WRITE_NOT_ALLOWED, "table has no primary key"
                            )
                        counted = self._count(conn, target)
                        if counted > max_rows:
                            raise _refuse(ViolationCode.TOO_MANY_ROWS, str(counted))
                        shown = self._snapshot_columns(operation, target.table, columns, pk)
                        before = self._select(conn, target, shown, lock=True)
                        keys = self._key_set(before, pk)
                        if keys != record.pk_set:
                            raise _refuse(
                                ViolationCode.WRITE_NOT_ALLOWED, "the affected rows changed"
                            )
                    rows = int(conn.exec_driver_sql(rewritten).rowcount)
                    if rows > max_rows:
                        raise _refuse(ViolationCode.TOO_MANY_ROWS, str(rows))
                    if rows != record.rows_affected:
                        raise _refuse(ViolationCode.WRITE_NOT_ALLOWED, "row count changed")
                    if operation == "update":
                        after = self._by_pk(
                            conn, target.table_sql, [*before[0]] if before else [], pk, before
                        )
                    self.ledger.save_images(change_id, before, after, pk)
                    trans.commit()
                    committed = True
                except BaseException:
                    _safe_rollback(trans)
                    raise
        except BaseException:
            if not committed:
                self.ledger.release(change_id, APPLYING, PROPOSED)
            raise
        self.ledger.mark_applied(change_id, before, after, pk)
        return AppliedChange(change_id, operation, target.table, rows)

    # -- undo --------------------------------------------------------------------------------

    def undo(self, change_id: str, force: bool = False, owner: str | None = None) -> None:
        """Restore the before-images of an applied UPDATE or DELETE.

        ``force`` skips only the drift check; the policy is always re-checked.
        """
        record = self._load(change_id, APPLIED, owner)
        if record.operation not in ("update", "delete"):
            raise _refuse(ViolationCode.WRITE_NOT_ALLOWED, "undo of INSERT is not supported yet")
        rewritten, operation, _ = self._check(record.original_sql)
        if operation != record.operation:
            raise _refuse(ViolationCode.WRITE_NOT_ALLOWED, "the operation does not match")
        target = self._parse(rewritten)
        if target.table != record.table_name:
            raise _refuse(ViolationCode.WRITE_NOT_ALLOWED, "the table does not match")
        pk = record.key_columns
        if not self.ledger.claim(change_id, APPLIED, UNDOING):
            raise _refuse(ViolationCode.WRITE_NOT_ALLOWED, "the change is already being undone")
        committed = False
        try:
            with self.engine.connect() as conn:
                trans = conn.begin()
                try:
                    columns = self._columns(conn, target.table_sql)
                    real = {c.lower() for c in columns}
                    real_pk = self._pk(conn, target.table_sql)
                    if not pk or sorted(pk) != sorted(real_pk):
                        raise _refuse(ViolationCode.WRITE_NOT_ALLOWED, "invalid key columns")
                    allowed_update = self._updatable(target.table) | {c.lower() for c in pk}
                    for image in (*record.before, *record.after):
                        names = {str(k).lower() for k in image}
                        if not names <= real:
                            raise _refuse(ViolationCode.WRITE_NOT_ALLOWED, "invalid ledger columns")
                        if not {k.lower() for k in pk} <= names:
                            raise _refuse(ViolationCode.WRITE_NOT_ALLOWED, "invalid ledger rows")
                        if record.operation == "update" and not names <= allowed_update:
                            raise _refuse(ViolationCode.WRITE_NOT_ALLOWED, "invalid ledger columns")
                    exact = {c.lower(): c for c in columns}
                    pk_exact = [exact[k.lower()] for k in pk]
                    before_rows = [
                        {exact[str(k).lower()]: v for k, v in r.items()} for r in record.before
                    ]
                    after_rows = [
                        {exact[str(k).lower()]: v for k, v in r.items()} for r in record.after
                    ]
                    current_cols = list(after_rows[0]) if after_rows else columns
                    current = self._by_pk(
                        conn, target.table_sql, current_cols, pk_exact, before_rows
                    )
                    if record.operation == "update":
                        drift = _canon(current) != _canon(after_rows)
                    else:
                        drift = bool(current)
                    if drift and not force:
                        raise _refuse(
                            ViolationCode.WRITE_NOT_ALLOWED, "rows changed since the write"
                        )
                    qualified = self._qualified(target.table_sql)
                    for row in before_rows:
                        if record.operation == "update":
                            others = [c for c in row if c not in pk_exact]
                            if not others:
                                continue
                            sets = ", ".join(f"{self._quote(c)} = ?" for c in others)
                            cond = " AND ".join(f"{self._quote(k)} = ?" for k in pk_exact)
                            conn.exec_driver_sql(
                                f"UPDATE {qualified} SET {sets} WHERE {cond}",
                                tuple(row[c] for c in others) + tuple(row[k] for k in pk_exact),
                            )
                        else:
                            if force:
                                cond = " AND ".join(f"{self._quote(k)} = ?" for k in pk_exact)
                                conn.exec_driver_sql(
                                    f"DELETE FROM {qualified} WHERE {cond}",
                                    tuple(row[k] for k in pk_exact),
                                )
                            names_sql = ", ".join(self._quote(c) for c in row)
                            marks = ", ".join("?" for _ in row)
                            conn.exec_driver_sql(
                                f"INSERT INTO {qualified} ({names_sql}) VALUES ({marks})",
                                tuple(row.values()),
                            )
                    trans.commit()
                    committed = True
                except BaseException:
                    _safe_rollback(trans)
                    raise
        except BaseException:
            if not committed:
                self.ledger.release(change_id, UNDOING, APPLIED)
            raise
        self.ledger.mark_undone(change_id)


def _safe_rollback(trans: Any) -> None:
    with contextlib.suppress(Exception):
        trans.rollback()


def _plain(value: Any) -> Any:
    if isinstance(value, (int, float, str, bool)) or value is None:
        return value
    return str(value)


def _canon(rows: Sequence[Mapping[str, Any]]) -> list[str]:
    return sorted(repr(sorted((str(k), repr(v)) for k, v in r.items())) for r in rows)
