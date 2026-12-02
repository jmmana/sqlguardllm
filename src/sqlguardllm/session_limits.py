"""Bounded process-local row budgets for delivered MCP results."""

from __future__ import annotations

import threading
from collections.abc import Iterable, Mapping
from time import monotonic


class RowBudgets:
    """Track returned rows by session and configured unqualified table name."""

    def __init__(self, limits: Mapping[str, int], window_seconds: int) -> None:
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
        self._window = window_seconds
        self._usage: dict[tuple[str, str], tuple[float, int]] = {}
        self._lock = threading.Lock()

    def _covered_tables(self, tables: Iterable[str]) -> set[str]:
        return {table.rsplit(".", 1)[-1].casefold() for table in tables} & self._limits.keys()

    def covers(self, tables: Iterable[str]) -> bool:
        """Return whether a result needs row accounting."""
        return bool(self._covered_tables(tables))

    def consume(self, session: str | None, tables: Iterable[str], rows: int) -> bool:
        """Charge all relevant tables atomically, or refuse without charging any."""
        if rows < 0:
            raise ValueError("delivered row count cannot be negative")
        matching = self._covered_tables(tables)
        if not matching or rows == 0:
            return True
        if not session:
            return False
        with self._lock:
            now = monotonic()
            updates = {}
            for table in matching:
                key = session, table
                expires, used = self._usage.get(key, (0.0, 0))
                if expires <= now:
                    expires, used = now + self._window, 0
                if used + rows > self._limits[table]:
                    return False
                updates[key] = expires, used + rows
            if len(self._usage) + len(updates.keys() - self._usage.keys()) > 10_000:
                self._usage = {key: entry for key, entry in self._usage.items() if entry[0] > now}
                if len(self._usage) + len(updates.keys() - self._usage.keys()) > 10_000:
                    return False
            self._usage.update(updates)
        return True
