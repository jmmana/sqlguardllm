"""Plan checks: ask the database what a query would cost before running it, and judge the answer.

Experimental: not covered by the 1.x stability guarantee (see docs/STABILITY.md); it may
change in a minor release.

The library never touches a database. :class:`PlanGuard` builds the ``EXPLAIN`` statements, you
run them on your own connection, and it reads the plan: estimated cost, estimated rows and which
tables are read in full. It only accepts a :class:`~sqlguardllm.CheckResult` the guard allowed,
so what is explained is always the **rewritten** SQL (row filters, masks and the limit applied),
never the model's own text. It never uses ``ANALYZE``, which would run the query.

    plans = PlanGuard("postgresql", max_cost=50_000, full_scan_tables={"events"})
    decision = guard.check(sql, context)
    verdict = plans.check(decision, lambda statements: my_runner(statements))
    if not verdict.ok:
        raise RuntimeError(verdict.message())
"""

from __future__ import annotations

import json
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from sqlguardllm._cost import ENGINES, CostEstimate, explain_statements, parse_plan
from sqlguardllm.result import CheckResult

__all__ = ["PlanGuard", "PlanReason", "PlanVerdict", "evaluate", "sqlalchemy_runner"]

OnExceed = Literal["deny", "warn"]
_SQLGLOT = {
    "postgresql": "postgres",
    "mysql": "mysql",
    "sqlite": "sqlite",
    "duckdb": "duckdb",
    "mssql": "tsql",
}


@dataclass(frozen=True)
class PlanReason:
    """One rule a plan broke. ``code`` is stable: ``max_cost``, ``max_rows``, ``full_scan`` or
    ``plan_unavailable``. ``detail`` names a number, a table or an exception type; it never holds
    the SQL, a context value or an error message."""

    code: str
    detail: str
    measured: float | None = None
    limit: float | None = None


@dataclass(frozen=True)
class PlanVerdict:
    """What the plan says about a query.

    ``action`` is ``allow`` (nothing broken), ``warn`` (broken, and ``on_exceed`` is ``warn``) or
    ``deny``. ``ok`` is false only for ``deny``. ``estimate`` is ``None`` when the plan could not
    be read.
    """

    action: str
    reasons: tuple[PlanReason, ...] = ()
    estimate: CostEstimate | None = None

    @property
    def ok(self) -> bool:
        return self.action != "deny"

    def message(self) -> str:
        """The reasons as one sentence, safe to show to a model or a person."""
        return "; ".join(f"{r.code}: {r.detail}" for r in self.reasons) or "within limits"


def _fmt(value: float) -> str:
    return f"{value:,.0f}" if abs(value) >= 100 else f"{value:g}"


def aliases(sql: str, engine: str) -> dict[str, str]:
    """Alias -> table name for the tables of ``sql``: SQLite and MySQL label a scan by its alias."""
    found: dict[str, str] = {}
    try:
        tree = sqlglot.parse_one(sql, read=_SQLGLOT.get(engine))
    except SqlglotError:
        return found
    for table in tree.find_all(exp.Table):
        if table.alias:
            found[table.alias.lower()] = table.name.lower()
    return found


def evaluate(
    estimate: CostEstimate,
    *,
    max_cost: float | None = None,
    max_rows: float | None = None,
    full_scan_tables: Collection[str] = (),
    names: Mapping[str, str] | None = None,
) -> list[PlanReason]:
    """The rules ``estimate`` breaks. A rule whose number the plan lacks is reported, not skipped:
    nothing is allowed on a metric nobody could read."""
    reasons: list[PlanReason] = []
    if max_cost is not None:
        if estimate.cost is None:
            reasons.append(PlanReason("plan_unavailable", "the plan has no cost"))
        elif estimate.cost > max_cost:
            reasons.append(
                PlanReason(
                    "max_cost",
                    f"cost {_fmt(estimate.cost)} is above {_fmt(max_cost)}",
                    estimate.cost,
                    max_cost,
                )
            )
    if max_rows is not None:
        if estimate.rows is None:
            reasons.append(PlanReason("plan_unavailable", "the plan has no row estimate"))
        elif estimate.rows > max_rows:
            reasons.append(
                PlanReason(
                    "max_rows",
                    f"rows {_fmt(estimate.rows)} is above {_fmt(max_rows)}",
                    estimate.rows,
                    max_rows,
                )
            )
    watched = {_last(name) for name in full_scan_tables}
    resolved = names or {}
    seen: set[str] = set()
    for scan in estimate.scans:
        table = resolved.get(scan.name.lower(), scan.name.lower())
        if scan.full and _last(table) in watched and table not in seen:
            seen.add(table)
            reasons.append(PlanReason("full_scan", f"{table} is read in full"))
    return reasons


def _last(name: str) -> str:
    return name.rsplit(".", 1)[-1].strip('[]"` ').lower()


class PlanGuard:
    """Judge the database's own plan for a query the guard allowed.

    Args:
        engine: SQLAlchemy backend name: ``postgresql``, ``mysql``, ``mssql``, ``duckdb`` or
            ``sqlite``.
        max_cost: Refuse above this planner cost, in the engine's own units (PostgreSQL, MySQL
            and SQL Server only).
        max_rows: Refuse above this estimated row count (not SQLite).
        full_scan_tables: Refuse a plan that reads one of these tables in full, whatever the cost.
        on_exceed: ``"deny"`` (default) or ``"warn"`` (the query may run; the verdict carries the
            reasons). A plan that can't be read follows the same setting.
    """

    def __init__(
        self,
        engine: str,
        *,
        max_cost: float | None = None,
        max_rows: float | None = None,
        full_scan_tables: Iterable[str] = (),
        on_exceed: OnExceed = "deny",
    ) -> None:
        if engine not in ENGINES:
            raise ValueError(f"plans are supported for {', '.join(sorted(ENGINES))}, not {engine}")
        for name, value, metric in (("max_cost", max_cost, "cost"), ("max_rows", max_rows, "rows")):
            if value is not None and (isinstance(value, bool) or value <= 0):
                raise ValueError(f"{name} must be a positive number")
            if value is not None and metric not in ENGINES[engine]:
                raise ValueError(f"{engine} plans carry no {metric}: {name} can't be enforced")
        if on_exceed not in ("deny", "warn"):
            raise ValueError('on_exceed must be "deny" or "warn"')
        tables = frozenset(str(t) for t in full_scan_tables)
        if max_cost is None and max_rows is None and not tables:
            raise ValueError("set max_cost, max_rows or full_scan_tables")
        self.engine = engine
        self.max_cost = max_cost
        self.max_rows = max_rows
        self.full_scan_tables = tables
        self.on_exceed: OnExceed = on_exceed

    def statements(self, result: CheckResult) -> list[str]:
        """The statements to run, in order, on one connection (see :func:`explain_statements`)."""
        return self._statements(self._sql(result))

    def _statements(self, sql: str) -> list[str]:
        statements = explain_statements(self.engine, sql)
        if statements is None:  # pragma: no cover - the constructor checked the engine
            raise ValueError(f"plans are not supported for {self.engine}")
        return statements

    @staticmethod
    def _sql(result: CheckResult) -> str:
        if not result.ok or result.sql is None:
            raise ValueError("only a query the guard allowed can be planned")
        return result.sql

    def check(
        self, result: CheckResult, run_explain: Callable[[Sequence[str]], str]
    ) -> PlanVerdict:
        """Run the plan through ``run_explain`` and judge it.

        ``run_explain`` receives the statements of :meth:`statements`, runs them in order on one
        connection and returns the plan text (the first column of the first row of the statement
        that returns one). Any failure of it, or an unreadable plan, is a ``plan_unavailable``
        reason, never an allowance.
        """
        sql = self._sql(result)
        try:
            estimate = parse_plan(self.engine, run_explain(self._statements(sql)))
        except Exception as exc:  # the database or the plan failed: don't run blind
            reason = PlanReason(
                "plan_unavailable", f"the plan could not be read ({type(exc).__name__})"
            )
            return PlanVerdict(self._action(), (reason,))
        reasons = evaluate(
            estimate,
            max_cost=self.max_cost,
            max_rows=self.max_rows,
            full_scan_tables=self.full_scan_tables,
            names=aliases(sql, self.engine),
        )
        if not reasons:
            return PlanVerdict("allow", (), estimate)
        return PlanVerdict(self._action(), tuple(reasons), estimate)

    def _action(self) -> str:
        return "warn" if self.on_exceed == "warn" else "deny"


def sqlalchemy_runner(
    connection: Any, bind: Mapping[str, Any] | None = None
) -> Callable[[Sequence[str]], str]:
    """A ``run_explain`` for a SQLAlchemy connection (anything with ``exec_driver_sql`` and a
    ``dialect.name``). It runs the statements in order and returns the plan text. Nothing is
    committed; roll the transaction back as you do for the query itself.

    ``bind`` gives the values of ``:name`` placeholders in the SQL (a verified query); the
    statements then run through ``text()``, with only the values each one uses."""

    def execute(statement: str) -> Any:
        if bind is None:
            return connection.exec_driver_sql(statement)
        from sqlalchemy import text  # noqa: PLC0415 - only needed with bound values

        used = {name: value for name, value in bind.items() if f":{name}" in statement}
        return connection.execute(text(statement), used)

    def run(statements: Sequence[str]) -> str:
        backend = connection.dialect.name
        if backend == "mssql":  # SHOWPLAN is a session setting: ON, the query returns the plan, OFF
            execute(statements[0])
            try:
                row = execute(statements[1]).fetchone()
            finally:
                execute(statements[2])
            if row is None:
                raise ValueError("SQL Server returned no plan")
            return _text(row[0])
        result = execute(statements[0])
        if backend == "sqlite":  # rows of (id, parent, notused, detail)
            return "\n".join(str(row[3]) for row in result)
        row = result.fetchone()
        if row is None:
            raise ValueError("the database returned no plan")
        return _text(row[1] if backend == "duckdb" else row[0])  # DuckDB: (key, value)

    return run


def _text(value: Any) -> str:
    if isinstance(value, bytes | bytearray):
        return bytes(value).decode()
    if isinstance(value, str):
        return value
    return json.dumps(value)  # psycopg may already decode json
