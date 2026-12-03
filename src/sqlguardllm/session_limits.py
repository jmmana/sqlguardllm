"""Bounded process-local row budgets for delivered MCP results."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterable, Mapping
from time import monotonic

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError


class RowBudgets:
    """Track returned rows by session and configured unqualified table name."""

    def __init__(
        self,
        limits: Mapping[str, int],
        window_seconds: int,
        *,
        reject_offset: bool = False,
        keyset_columns: Mapping[str, str] | None = None,
        keyset_page_limit: int = 0,
        fixed_aggregate_sources: Iterable[str] = (),
    ) -> None:
        if type(reject_offset) is not bool:
            raise ValueError("reject_offset must be true or false")
        self._reject_offset = reject_offset
        if type(window_seconds) is not int or window_seconds < 1:
            raise ValueError("row budget window must be a positive number of seconds")
        if any(
            not table.isidentifier() or type(limit) is not int or limit < 1
            for table, limit in limits.items()
        ):
            raise ValueError("row budgets require unqualified table names and positive limits")
        self._limits = {table.casefold(): limit for table, limit in limits.items()}
        if len(self._limits) != len(limits):
            raise ValueError("duplicate row budget table names")
        self._keyset_columns: dict[str, str] = {}
        for table, column in (keyset_columns or {}).items():
            name = table.casefold() if isinstance(table, str) else ""
            if name not in self._limits or not isinstance(column, str) or not column.isidentifier():
                raise ValueError("keyset_columns requires budgeted tables and unqualified columns")
            if name in self._keyset_columns:
                raise ValueError("duplicate keyset_columns table names")
            self._keyset_columns[name] = column.casefold()
        if type(keyset_page_limit) is not int or keyset_page_limit < 0:
            raise ValueError("keyset_page_limit must be a nonnegative integer")
        if keyset_page_limit and not self._keyset_columns:
            raise ValueError("keyset_page_limit requires keyset_columns")
        self._page_limits = dict.fromkeys(self._keyset_columns, keyset_page_limit)
        self._fixed_aggregate_sources = {source.casefold() for source in fixed_aggregate_sources}
        if not self._fixed_aggregate_sources <= self._limits.keys():
            raise ValueError("fixed_aggregate_sources must name budgeted tables")
        self._window = window_seconds
        self._usage: dict[tuple[str, str], tuple[float, int]] = {}
        self._page_usage: dict[tuple[str, str], tuple[float, int]] = {}
        self._lock = threading.Lock()

    def _covered_tables(self, tables: Iterable[str]) -> set[str]:
        return {table.rsplit(".", 1)[-1].casefold() for table in tables} & self._limits.keys()

    def covers(self, tables: Iterable[str]) -> bool:
        """Return whether a result needs row accounting."""
        return bool(self._covered_tables(tables))

    def permits_offset(self, sql: str, dialect: str, tables: Iterable[str]) -> bool:
        """When enabled, allow only a literal zero offset on budgeted sources."""
        if not self._reject_offset or not self.covers(tables):
            return True
        try:
            statement = sqlglot.parse_one(sql, read=dialect)
        except SqlglotError:
            return False
        for offset in statement.find_all(exp.Offset):
            value = offset.expression
            if not isinstance(value, exp.Literal) or not value.is_int or value.this != "0":
                return False
        return True

    def permits_keyset(
        self,
        sql: str,
        dialect: str,
        tables: Iterable[str],
        session: Callable[[], str | None] | None = None,
    ) -> bool:
        """Reserve an allowed keyset request before it reaches the database."""
        if not self._keyset_columns:
            return True
        if not self._covered_tables(tables).intersection(self._keyset_columns):
            return True
        try:
            statement = sqlglot.parse_one(sql, read=dialect)
        except SqlglotError:
            return False
        if not isinstance(statement, exp.Select) or not statement.args.get("limit"):
            return True
        source = statement.args.get("from_")
        table = source.this if isinstance(source, exp.From) else None
        if (
            not isinstance(table, exp.Table)
            or statement.args.get("joins")
            or statement.args.get("with_")
        ):
            return True
        source_name = table.name.casefold()
        key = self._keyset_columns.get(source_name)
        order, where = statement.args.get("order"), statement.args.get("where")
        if key is None or not isinstance(order, exp.Order) or not isinstance(where, exp.Where):
            return True
        if not order.expressions:
            return True

        def source_column(node: exp.Expr) -> str | None:
            if (
                isinstance(node, exp.Column)
                and not node.db
                and (not node.table or node.table.casefold() == table.alias_or_name.casefold())
            ):
                return node.name.casefold()
            return None

        def sort_column(node: exp.Expr) -> str | None:
            if isinstance(node, exp.Literal) and node.is_int:
                try:
                    position = int(node.name)
                except ValueError:
                    return None
                if not 1 <= position <= len(statement.expressions):
                    return None
                target = statement.expressions[position - 1]
                return source_column(target.this if isinstance(target, exp.Alias) else target)
            if isinstance(node, exp.Column) and not node.table and not node.db:
                aliases = [
                    projection.this
                    for projection in statement.expressions
                    if isinstance(projection, exp.Alias)
                    and projection.alias.casefold() == node.name.casefold()
                ]
                if aliases:
                    return source_column(aliases[0]) if len(aliases) == 1 else None
            return source_column(node)

        def matches_cursor(columns: exp.Expr, bounds: exp.Expr) -> bool:
            if isinstance(bounds, exp.Literal):
                return source_column(columns) == key
            if not isinstance(columns, exp.Tuple) or not isinstance(bounds, exp.Tuple):
                return False
            width = len(columns.expressions)
            if width < 2 or width != len(bounds.expressions) or width > len(order.expressions):
                return False
            cursor_columns = [source_column(column.unnest()) for column in columns.expressions]
            sort_columns = [sort_column(sort.this) for sort in order.expressions[:width]]
            return (
                None not in cursor_columns
                and cursor_columns == sort_columns
                and all(isinstance(bound.unnest(), exp.Literal) for bound in bounds.expressions)
            )

        if sort_column(order.expressions[0].this) != key:
            return True
        for node in where.walk(prune=lambda node: isinstance(node, exp.Query)):
            if isinstance(node, (exp.GT, exp.GTE, exp.LT, exp.LTE)):
                left, right = node.this.unnest(), node.expression.unnest()
                if matches_cursor(left, right) or matches_cursor(right, left):
                    if session is None or not self._page_limits[source_name]:
                        return False
                    return self._consume(
                        session(), {source_name}, 1, self._page_limits, self._page_usage
                    )
        return True

    def permits_aggregate_shape(self, sql: str, dialect: str, tables: Iterable[str]) -> bool:
        """Require direct whole-cohort aggregates on explicitly configured sources."""
        if not self._fixed_aggregate_sources:
            return True
        if not self._covered_tables(tables).intersection(self._fixed_aggregate_sources):
            return True
        try:
            statement = sqlglot.parse_one(sql, read=dialect)
        except SqlglotError:
            return False
        if not isinstance(statement, exp.Select) or any(
            value for key, value in statement.args.items() if key not in {"from_", "expressions"}
        ):
            return False
        source = statement.args.get("from_")
        table = source.this if isinstance(source, exp.From) else None
        if not isinstance(table, exp.Table) or not isinstance(table.this, exp.Identifier):
            return False
        if any(
            value
            for key, value in table.args.items()
            if key not in {"this", "db", "catalog", "alias"}
        ):
            return False
        if table.name.casefold() not in self._fixed_aggregate_sources:
            return False
        for projection in statement.expressions:
            target = projection.this if isinstance(projection, exp.Alias) else projection
            if not isinstance(target, (exp.Count, exp.Sum, exp.Avg)):
                return False
            if any(value for key, value in target.args.items() if key not in {"this", "big_int"}):
                return False
            if isinstance(target.this, exp.Star) and isinstance(target, exp.Count):
                if any(target.this.args.values()):
                    return False
                continue
            if not isinstance(target.this, exp.Column) or not isinstance(
                target.this.this, exp.Identifier
            ):
                return False
        return bool(statement.expressions)

    def exhausted(self, session: str, tables: Iterable[str]) -> bool:
        """Check whether a source is already at its limit before executing a read."""
        covered = self._covered_tables(tables)
        if not covered:
            return False
        with self._lock:
            now = monotonic()
            for table in covered:
                expires, used = self._usage.get((session, table), (now, 0))
                if expires > now and used >= self._limits[table]:
                    return True
        return False

    def consume(self, session: str | None, tables: Iterable[str], rows: int) -> bool:
        """Charge all relevant tables atomically, or refuse without charging any."""
        if rows < 0:
            raise ValueError("delivered row count cannot be negative")
        return self._consume(session, self._covered_tables(tables), rows, self._limits, self._usage)

    def _consume(
        self,
        session: str | None,
        tables: set[str],
        count: int,
        limits: Mapping[str, int],
        usage: dict[tuple[str, str], tuple[float, int]],
    ) -> bool:
        if not tables or count == 0:
            return True
        if not session:
            return False
        with self._lock:
            now = monotonic()
            updates = {}
            for table in tables:
                key = session, table
                expires, used = usage.get(key, (0.0, 0))
                if expires <= now:
                    expires, used = now + self._window, 0
                if used + count > limits[table]:
                    return False
                updates[key] = expires, used + count
            if len(usage) + len(updates.keys() - usage.keys()) > 10_000:
                expired = [key for key, entry in usage.items() if entry[0] <= now]
                for key in expired:
                    del usage[key]
                if len(usage) + len(updates.keys() - usage.keys()) > 10_000:
                    return False
            usage.update(updates)
        return True
