"""MCP server: a database tool for any MCP client that can't write, see hidden data or escape
row filters.

The tool names and the core ``query`` result are stable. Extra result fields and the
write, procedure and taint tools are experimental: not covered by the 1.x stability guarantee (see
docs/STABILITY.md); they may change in a minor release.

    sqlguardllm mcp --policy policy.yaml --db sqlite:///demo.db --context '{"user": {"id": 7}}'

Needs the optional extra ``pip install "sqlguardllm[mcp]"`` (MCP Python SDK, SQLAlchemy, PyYAML);
``import sqlguardllm`` never imports this module. Every query goes through
:meth:`~sqlguardllm.Guard.check` and runs in a transaction that is read-only where the database
supports it, bounded by a timeout, and always rolled back. The context and the database URL never
appear in tool results, error messages or logs.
"""

from __future__ import annotations

import base64
import copy
import dataclasses
import functools
import inspect as pyinspect
import logging
import math
import re
import threading
import time
import uuid
from collections.abc import AsyncIterator, Callable, Collection, Iterable, Mapping, Sequence
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from datetime import time as clock_time
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any, Literal, cast

import anyio.to_thread
import sqlglot
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, ConfigDict, Field, with_config
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.engine import Connection, Engine, Inspector
from sqlalchemy.engine.interfaces import ReflectedColumn, ReflectedForeignKeyConstraint
from sqlalchemy.exc import (
    ArgumentError,
    DBAPIError,
    NoSuchModuleError,
    NoSuchTableError,
    SQLAlchemyError,
)
from sqlglot.errors import SqlglotError
from typing_extensions import TypedDict

from sqlguardllm import __version__
from sqlguardllm._compiled import Compiled
from sqlguardllm._cost import ENGINES, CostEstimate, explain_statements, parse_plan
from sqlguardllm._names import TableName, find, norm, parse_table_entry
from sqlguardllm.audit import AuditEvent, AuditLog, audit_catalog, audit_subject
from sqlguardllm.auth import AuthError, OIDCVerifier, claims_to_context
from sqlguardllm.catalog import (
    Catalog,
    CatalogError,
    check_against_policy,
    to_bound,
)
from sqlguardllm.demo import DEMO_NOTICE
from sqlguardllm.explain import Explanation
from sqlguardllm.guard import Guard
from sqlguardllm.ledger import Ledger
from sqlguardllm.messages import violation
from sqlguardllm.plan import PlanGuard, aliases, evaluate, sqlalchemy_runner
from sqlguardllm.policy import Policy
from sqlguardllm.policy_set import PolicySet
from sqlguardllm.result import PolicyError, Violation, ViolationCode, violation_to_dict
from sqlguardllm.result_delivery import DeliveryDenied, ResultPolicy
from sqlguardllm.rules.limit import current_limit
from sqlguardllm.rules.taint import reads_untrusted, touches_sensitive, view_taint
from sqlguardllm.session_limits import RowBudgets
from sqlguardllm.write_errors import WriteRefused
from sqlguardllm.write_runtime import WriteRuntime

__all__ = ["DEFAULT_MAX_ROWS", "DEFAULT_TIMEOUT", "create_server"]

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT = 30.0
"""Seconds a query may run before it is cancelled."""

_STDIO_SESSION = "stdio"
_MAX_SESSIONS = 10_000  # taint state kept for at most this many sessions
"""The one session of a stdio process."""

DEFAULT_MAX_ROWS = 1000
"""Rows returned per query when the policy has no ``max_rows``."""

_TEXT: dict[str, dict[str, str]] = {
    "not_found": {
        "en": "{table} was not found in the database",
        "es": "{table} no existe en la base de datos",
    },
    "bad_name": {
        "en": "{name!r} is not a valid table name",
        "es": "{name!r} no es un nombre de tabla válido",
    },
    "timeout": {
        "en": "The query took longer than {seconds:g} s and was cancelled",
        "es": "La consulta tardó más de {seconds:g} s y se canceló",
    },
    "rejected_by_db": {
        "en": "The database rejected the query: {detail}",
        "es": "La base de datos rechazó la consulta: {detail}",
    },
    "too_costly": {
        "en": (
            "The query is too expensive: the database estimates {estimate}, above the limit of "
            "{limit}. Add a filter (WHERE) or select fewer columns and try again"
        ),
        "es": (
            "La consulta es demasiado costosa: la base de datos estima {estimate}, por encima "
            "del límite de {limit}. Añade un filtro (WHERE) o selecciona menos columnas e "
            "inténtalo de nuevo"
        ),
    },
    "unknown_verified": {
        "en": "There is no verified query with that id for your role",
        "es": "No hay ninguna consulta verificada con ese id para tu rol",
    },
    "full_scan": {
        "en": (
            "The query would read {tables} in full. Add a filter (WHERE) on an indexed column "
            "and try again"
        ),
        "es": (
            "La consulta leería {tables} completa. Añade un filtro (WHERE) sobre una columna "
            "con índice e inténtalo de nuevo"
        ),
    },
    "plan_warning": {
        "en": "Warning, the query ran anyway: {detail}",
        "es": "Aviso, la consulta se ejecutó de todos modos: {detail}",
    },
    "cost_unknown": {
        "en": "The query cost could not be estimated, so the query was not run: {detail}",
        "es": "No se pudo estimar el costo de la consulta, así que no se ejecutó: {detail}",
    },
    "unavailable": {
        "en": "The database is not available right now; try again later",
        "es": "La base de datos no está disponible en este momento; inténtalo más tarde",
    },
}

# SQLAlchemy backend name -> sqlglot dialect, to warn when the policy targets another database.
_SQLGLOT_DIALECTS = {
    "postgresql": "postgres",
    "mssql": "tsql",
    "sqlite": "sqlite",
    "mysql": "mysql",
    "mariadb": "mariadb",
    "oracle": "oracle",
    "hana": "hana",
    "duckdb": "duckdb",
    "snowflake": "snowflake",
    "bigquery": "bigquery",
    "trino": "trino",
    "databricks": "databricks",
    "redshift": "redshift",
}

# Module-level so the SDK can evaluate the annotations of the tool functions.
_TableArg = Annotated[str, Field(description="Table name, as list_tables shows it")]
_SqlArg = Annotated[str, Field(description="One SELECT query, in the dialect list_tables reports")]


# Typed results. The extra keys that appear only sometimes (advice, estimate, taint fields) are
# allowed, so the schema names what is always there without hiding the rest.
@with_config(ConfigDict(extra="allow"))
class RewritesOut(TypedDict):
    row_filters: list[str]
    masked_columns: dict[str, str]
    limit_added: bool


@with_config(ConfigDict(extra="allow"))
class QueryOutput(TypedDict):
    status: Literal["allowed", "rewritten", "warned"]
    columns: list[str]
    rows: list[list[Any]]
    row_count: int
    limit_reached: bool
    truncated: bool
    applied_limit: int | None
    rewrites: RewritesOut
    warnings: list[str]


@with_config(ConfigDict(extra="allow"))
class ExplainOutput(TypedDict):
    ok: bool
    tables: list[str]
    columns: dict[str, list[str]]
    unresolved_columns: list[str]
    masked_columns: dict[str, str]
    aggregate_only: dict[str, int]
    row_filters: dict[str, str]
    limit: int | None
    violations: list[dict[str, Any]]


@with_config(ConfigDict(extra="allow"))
class ListTablesOutput(TypedDict):
    dialect: str
    max_rows: int
    tables: list[dict[str, Any]]


@with_config(ConfigDict(extra="allow"))
class DescribeTableOutput(TypedDict):
    table: str
    columns: list[dict[str, Any]]
    foreign_keys: list[dict[str, Any]]
    rows_filtered_for_user: bool
    required_filters: list[str]
    aggregate_only: int | None
    select_star_allowed: bool


@with_config(ConfigDict(extra="allow"))
class VerifiedQueriesOutput(TypedDict):
    catalog_version: str
    queries: list[dict[str, Any]]


_QueryIdArg = Annotated[
    str, Field(description="Id of a verified query, as list_verified_queries shows it")
]
_ParamsArg = Annotated[
    dict[str, Any] | None, Field(description="Values for the parameters that query declares")
]

_READ_ONLY = ToolAnnotations(
    read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False
)
_WRITE = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=False
)

_ChangeArg = Annotated[str, Field(description="Change id returned by propose_write")]
_WriteSqlArg = Annotated[
    str, Field(description="One INSERT, UPDATE or DELETE statement on a single table")
]

_WRITE_INSTRUCTIONS = """
Controlled writes are enabled: propose_write shows what a change would do without changing
anything, apply_write and undo change the data only after the person approves."""

_APPROVAL_TEXT = {
    "en": "Approval is required for this change and was not given; nothing was changed",
    "es": "Esta modificación requiere aprobación y no se dio; no se cambió nada",
}


class _Approval(BaseModel):
    """The one question asked to the person. Only a real boolean counts as a yes."""

    approve: bool = Field(strict=True, description="Approve this change?")


_INSTRUCTIONS = """\
Read-only SQL access to a database, guarded by sqlguardllm.
Write {dialect} SQL: one SELECT per call (CTEs and subqueries are fine).
Start with list_tables, then describe_table for the tables you need.
Every query is checked against a policy: only the listed tables and columns, no writes,
no dangerous functions. Rows are filtered for the current user automatically and limited
to {max_rows} per query. When a query is rejected, the error says why: fix the query and
try again instead of working around the policy. If a result says truncated, you did not see
every row: narrow the query or aggregate."""


_VERIFIED_INSTRUCTIONS = """
Verified queries are approved definitions of business metrics. When one fits the question, call
list_verified_queries and then run_verified_query with its id and typed values instead of writing
SQL: the definition is reviewed and the SQL is owned by the server."""


def _approval_mode(writes: Any) -> str:
    """The approval setting of a writes policy ("required" unless it says "none")."""
    if isinstance(writes, Mapping):
        value = writes.get("approval", "required")
    else:
        value = getattr(writes, "approval", "required")
    return "none" if value == "none" else "required"


def _first_line(text: str, secret: str | None = None) -> str:
    lines = text.strip().splitlines()
    line = lines[0].strip() if lines else ""
    if secret:
        line = line.replace(secret, "***")
    return line[:300]


def _without_values(detail: str, sql: str) -> str:
    """The database error without the quoted texts that ``sql`` does not have: they can be data.

    ``CAST(name AS INT)`` fails with the name in the message, maybe of a row that the filter
    leaves out, or of one person in a table that only gives totals.
    """
    # Some drivers give "(1054, 'the message')".
    detail = re.sub(r"""^\((\d+), b?(["'])(.*?)(\2\))?$""", r"\1: \3", detail)
    for quote in "\"'":
        end = rf"{quote}(?!\w)"  # the quote of "doesn't" opens and closes nothing
        position = 0
        while opening := re.compile(rf"(?<!\w){quote}").search(detail, position):
            start = opening.end()
            closing = re.compile(end).search(detail, start)
            if closing is None or detail[start : closing.start()] not in sql:
                # Up to the last quote: the value can have quotes of its own.
                last = detail.rfind(quote, start)
                detail = f"{detail[:start]}***{detail[last:] if last > 0 else ''}"
                break
            position = closing.end()
    return re.sub(r"(\bvalue\s*[=:]\s*)-?[\d.]+", r"\1***", detail)


def _jsonable(value: Any) -> Any:
    """A database value as JSON: exact decimals stay exact, binary becomes base64."""
    if value is None or isinstance(value, bool | int | str):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, Decimal):
        if not value.is_finite():
            return str(value)
        if value == value.to_integral_value():
            return int(value)
        as_float = float(value)
        return as_float if Decimal(repr(as_float)) == value else str(value)
    if isinstance(value, datetime | date | clock_time):
        return value.isoformat()
    if isinstance(value, timedelta):
        return value.total_seconds()
    if isinstance(value, bytes | bytearray | memoryview):
        return base64.b64encode(bytes(value)).decode("ascii")
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, list | tuple):
        return [_jsonable(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    return str(value)


def _type_name(column_type: Any) -> str:
    try:
        return str(column_type)
    except Exception:  # some reflected types can't be rendered without a dialect
        return type(column_type).__name__


def _violation_text(
    violations: tuple[Violation, ...] | list[Violation], *, include_fix: bool = False
) -> str:
    return "\n".join(
        f"{item.code.value}: {item.message} ({item.fix})"
        if include_fix and item.fix is not None
        else f"{item.code.value}: {item.message}"
        for item in violations
    )


def _begin_read_only(
    conn: Connection, timeout: float, *, snapshot: bool = False
) -> Callable[[], None]:
    """Make the open transaction read-only and bounded in time, as far as the backend allows.

    Returns a function that undoes per-query settings before the connection goes back to the
    pool. Backends not listed here rely on the read-only database user and the final rollback.
    :func:`_has_timeout` must say the same about which backends bound the time.
    """
    backend = conn.dialect.name
    dbapi: Any = conn.connection.dbapi_connection
    millis = max(1, math.ceil(timeout * 1000))
    if backend == "sqlite":
        conn.exec_driver_sql("PRAGMA query_only = ON")
        if snapshot and not dbapi.in_transaction:
            # SQLite's legacy driver mode does not start a transaction for SELECT.
            conn.exec_driver_sql("BEGIN")
        deadline = time.monotonic() + timeout
        dbapi.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
        return lambda: dbapi.set_progress_handler(None, 0)
    if backend == "postgresql":
        conn.exec_driver_sql(
            "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"
            if snapshot
            else "SET TRANSACTION READ ONLY"
        )
        conn.exec_driver_sql(f"SET LOCAL statement_timeout = {millis}")
    elif backend in ("mysql", "mariadb"):
        if getattr(conn.dialect, "is_mariadb", False):
            conn.exec_driver_sql(f"SET SESSION max_statement_time = {millis / 1000:.3f}")
        else:
            conn.exec_driver_sql(f"SET SESSION max_execution_time = {millis}")
        conn.exec_driver_sql("START TRANSACTION READ ONLY")
    elif backend == "oracle":
        conn.exec_driver_sql("SET TRANSACTION READ ONLY")
        if hasattr(dbapi, "call_timeout"):
            dbapi.call_timeout = millis
    elif backend == "mssql" and hasattr(dbapi, "timeout"):
        dbapi.timeout = math.ceil(timeout)  # pyodbc's query timeout, in seconds
    elif backend == "mssql" and conn.dialect.driver == "pymssql":
        dbapi._conn.query_timeout = math.ceil(timeout)  # _mssql.MSSQLConnection, in seconds
    elif backend == "snowflake":
        conn.exec_driver_sql(
            f"ALTER SESSION SET STATEMENT_TIMEOUT_IN_SECONDS = {math.ceil(timeout)}"
        )
    elif backend == "trino":
        # The client only keeps the property once it has read the whole answer.
        done = conn.exec_driver_sql(f"SET SESSION query_max_run_time = '{millis}ms'")
        if done.returns_rows:
            done.fetchall()
    elif backend == "clickhousedb" and _clickhouse_can_limit(dbapi):
        conn.execution_options(settings={"max_execution_time": math.ceil(timeout)})
    elif backend == "hana":
        # hdbcli sets it per cursor, and SQLAlchemy opens one for each statement.
        def limit(_conn: Any, cursor: Any, *_: Any) -> None:
            if hasattr(cursor, "setquerytimeout"):
                cursor.setquerytimeout(math.ceil(timeout))

        event.listen(conn, "before_cursor_execute", limit)
        return lambda: event.remove(conn, "before_cursor_execute", limit)
    return lambda: None


def _clickhouse_can_limit(dbapi: Any) -> bool:
    """False for a user that may not change settings (``readonly = 1``): the query would fail."""
    setting = dbapi.client.server_settings.get("max_execution_time")
    return setting is None or not setting.readonly


def _has_timeout(engine: Engine) -> bool:
    """Whether :func:`_begin_read_only` can bound the time of a query on this engine."""
    backend, driver = engine.dialect.name, engine.dialect.driver
    if backend in ("sqlite", "postgresql", "mysql", "mariadb", "oracle", "snowflake", "trino"):
        return True
    if backend == "mssql":
        return driver in ("pyodbc", "pymssql")
    if backend == "hana":
        return driver == "hdbcli"
    if backend != "clickhousedb":
        return False
    try:
        with engine.connect() as conn:
            return _clickhouse_can_limit(conn.connection.dbapi_connection)
    except Exception:  # unreachable now: the table checks report it
        return True


Estimator = Callable[[Connection, str], CostEstimate]
"""Gets the planner's estimate for a query on an open connection (``EXPLAIN``, never run it)."""

_COST_BACKENDS = tuple(ENGINES)


def _explain_estimate(
    conn: Connection, sql: str, binds: Mapping[str, Any] | None = None
) -> CostEstimate:
    """Ask the engine for its plan in JSON and read the estimate. Never executes ``sql``."""
    backend = conn.dialect.name
    statements = explain_statements(backend, sql)
    if statements is None:
        raise ValueError(f"cost estimates are not supported for {backend}")
    return parse_plan(backend, sqlalchemy_runner(conn, bind=binds)(statements))


def _fmt(value: float) -> str:
    return f"{value:,.0f}" if value >= 100 else f"{value:g}"


class _CostRefused(Exception):
    """The cost guard refused the query; the message is for the model."""


class _SessionState:
    """Taint sources of one MCP session."""

    __slots__ = ("sources",)

    def __init__(self) -> None:
        self.sources: set[str] = set()


class _Tools:
    """The four tools, bound to one guard, one database and one caller's context."""

    def __init__(
        self,
        guard: Guard,
        engine: Engine,
        context: Mapping[str, Any] | None,
        language: str,
        timeout: float,
        *,
        max_cost: float | None = None,
        max_plan_rows: float | None = None,
        plan_full_scan: frozenset[str] = frozenset(),
        plan_on_exceed: str = "deny",
        estimator: Estimator | None = None,
        session_id: Callable[[], str | None] | None = None,
        single_session: bool = False,
    ) -> None:
        # Taint per session. An explicit resolver wins; then single_session (stdio); otherwise the
        # state is keyed by the transport's mcp-session-id header, and a call without one counts as
        # tainted (fail closed).
        self._explicit_resolver = session_id is not None or single_session
        self._session_id: Callable[[], str | None]
        if session_id is not None:
            self._session_id = session_id
        elif single_session:
            self._session_id = lambda: _STDIO_SESSION
        else:
            self._session_id = lambda: None
        self._tainted: dict[str, set[str]] = {}
        self._sessions: dict[
            str, _SessionState
        ] = {}  # bounded by _MAX_SESSIONS, oldest dropped first
        self._taint_lock = threading.Lock()
        # Views resolved at startup: base names (casefolded) that count as sensitive/untrusted.
        self.extra_sensitive: frozenset[str] = frozenset()
        self.extra_untrusted: frozenset[str] = frozenset()
        self.result_policy: ResultPolicy | None = None
        self.row_budgets: RowBudgets | None = None
        self.catalog: Catalog | None = None  # verified queries, opt-in (experimental)
        self.max_cost = max_cost
        self.max_plan_rows = max_plan_rows
        self.plan_full_scan = plan_full_scan
        self.plan_on_exceed = plan_on_exceed
        self.estimator = estimator
        self.guard = guard
        self.engine = engine
        self._context = context
        self.language = language
        self.timeout = timeout
        policy = guard.policy
        self.dialect = policy.dialect
        self.max_rows = policy.max_rows if policy.max_rows is not None else DEFAULT_MAX_ROWS
        # The policy compiled by the guard: names already normalized for the dialect.
        self.compiled: Compiled = guard._compiled
        # The same policy with one more row allowed, used to run the query so that a result that
        # fills the cap can be told apart from one that was cut at it. Only the limit differs.
        self._probe: Guard | None = (
            Guard(dataclasses.replace(policy, max_rows=policy.max_rows + 1), language=language)
            if policy.max_rows is not None
            else None
        )
        self._password = engine.url.password if isinstance(engine.url.password, str) else None

    # Helpers ---------------------------------------------------------------------------------

    def _text(self, key: str, **values: Any) -> str:
        templates = _TEXT[key]
        return templates.get(self.language, templates["en"]).format(**values)

    @property
    def _taint_enabled(self) -> bool:
        return bool(self.compiled.untrusted or self.compiled.sensitive)

    @staticmethod
    def _session_object(ctx: Context | None) -> str | None:
        """The server-assigned MCP session id of a call (the ``mcp-session-id`` header), or None.

        The SDK builds a new session object for every request, so only the id the transport
        assigned identifies a client over several calls. Without it (stdio, in-process, a
        stateless server) the session can't be told, and an unknown session counts as tainted.
        """
        if ctx is None:
            return None
        try:
            headers = ctx.headers
        except Exception:  # no request headers: unknown session
            return None
        value = headers.get("mcp-session-id") if headers is not None else None
        return value if isinstance(value, str) and value else None

    def _taint_sources(self, ctx: Context | None = None) -> set[str] | None:
        """What tainted this session, or None when the session is unknown (treated as tainted)."""
        if self._explicit_resolver:
            key = self._session_id()
            if key is None:
                return None
            with self._taint_lock:
                return set(self._tainted.get(key, ()))
        session = self._session_object(ctx)
        if session is None:
            return None
        with self._taint_lock:
            state = self._sessions.get(session)
            return set(state.sources) if state is not None else set()

    def _sensitive_in(self, explanation: Explanation) -> frozenset[str]:
        """Sensitive tables the query reads, including views that read a sensitive table."""
        found = set(touches_sensitive(explanation, self.compiled))
        found.update(
            table
            for table in explanation.tables
            if table.rsplit(".", 1)[-1].casefold() in self.extra_sensitive
        )
        return frozenset(found)

    def _untrusted_in(self, explanation: Explanation, sql: str | None = None) -> frozenset[str]:
        """Untrusted columns the query reads, including views that read an untrusted column."""
        found = set(reads_untrusted(explanation, self.compiled, sql))
        found.update(
            f"{table}.*"
            for table in explanation.tables
            if table.rsplit(".", 1)[-1].casefold() in self.extra_untrusted
        )
        return frozenset(found)

    def _taint_refusal(
        self, explanation: Explanation, sql: str | None = None, ctx: Context | None = None
    ) -> Violation | None:
        """The ``tainted_session`` violation when the query must be refused, else None.

        Refused: a sensitive table in a tainted or unknown session, and a query that reads an
        untrusted column and a sensitive table at once (the result would carry both).
        """
        sensitive = self._sensitive_in(explanation)
        if not sensitive:
            return None
        reading = self._untrusted_in(explanation, sql)
        previous = self._taint_sources(ctx)
        tables = ", ".join(sorted(sensitive))
        if previous is None:
            detail = f"{tables} can't be read: the session is unknown, so it is treated as tainted"
        elif previous or reading:
            origin = ", ".join(sorted(previous | reading))
            detail = f"{tables} can't be read after reading untrusted data from {origin}"
        else:
            return None
        return violation(ViolationCode.TAINTED_SESSION, detail, self.language)

    def _taint(self, sources: Iterable[str], ctx: Context | None = None) -> None:
        if self._explicit_resolver:
            key = self._session_id()
            if key is not None:
                with self._taint_lock:
                    self._tainted.setdefault(key, set()).update(sources)
            return
        session = self._session_object(ctx)
        if session is None:
            return
        with self._taint_lock:
            state = self._sessions.get(session)
            if state is None:
                while len(self._sessions) >= _MAX_SESSIONS:
                    del self._sessions[next(iter(self._sessions))]  # the oldest session
                state = _SessionState()
                self._sessions[session] = state
            state.sources.update(sources)

    def _audit_taint_refusal(self, sql: str, refusal: Violation) -> None:
        """Record that the taint refusal blocked a query the guard had allowed."""
        audit = getattr(self.guard, "_audit", None)
        if audit is None:
            return
        try:
            audit.record(
                sql=sql,
                dialect=self.guard.policy.dialect,
                policy_fingerprint=getattr(self.guard, "_fingerprint", ""),
                role=getattr(self.guard, "_role", None),
                allowed=False,
                violation_codes=[refusal.code.value],
                tables=self.guard.explain(sql, self._context).tables,
                duration_ms=0.0,
                context=self._context,
            )
        except Exception:  # auditing must never turn a refusal into an allowance
            logger.warning("audit of a taint refusal failed")

    def _hidden(self, table: TableName) -> frozenset[str]:
        """Hidden columns of a table, casefolded. Matching by name alone hides more, never less."""
        return frozenset(
            column.casefold()
            for entry, columns in self.compiled.hidden.items()
            if entry.name == table.name
            for column in columns
        )

    def _masked(self, table: TableName) -> dict[str, str]:
        """Masked columns of a table, casefolded, with their strategy."""
        entry = self._marker(self.compiled.masked.keys(), table)
        if entry is None:
            return {}
        return {
            column.casefold(): strategy for column, strategy in self.compiled.masked[entry].items()
        }

    def _marker(self, entries: Iterable[TableName], table: TableName) -> TableName | None:
        return find(entries, table, self.compiled.default_schema)

    def _allowed_tables(self, inspector: Inspector) -> list[TableName]:
        if self.compiled.tables is not None:
            return list(self.compiled.tables)
        schema = self.guard.policy.default_schema
        names = inspector.get_table_names(schema=schema)
        names += inspector.get_view_names(schema=schema)
        dialect = self.compiled.dialect
        return sorted({TableName(name=norm(name, dialect), db=schema) for name in names}, key=str)

    def _resolve(self, name: str) -> TableName:
        """The policy entry for a table name written by the model, or a tool error."""
        try:
            ref = parse_table_entry(name, self.compiled.dialect, self.compiled.dialect_name)
        except (PolicyError, SqlglotError, ValueError):
            raise ToolError(self._text("bad_name", name=name)) from None
        if self.compiled.tables is None:
            return ref
        entry = find(self.compiled.tables, ref, self.compiled.default_schema)
        if entry is None:
            item = violation(ViolationCode.TABLE_NOT_ALLOWED, name, self.language)
            raise ToolError(_violation_text([item]))
        return entry

    @staticmethod
    def _location(table: TableName) -> tuple[str, str | None]:
        schema = ".".join(part for part in (table.catalog, table.db) if part) or None
        return table.name, schema

    def _columns(self, inspector: Inspector, table: TableName) -> list[ReflectedColumn]:
        name, schema = self._location(table)
        hidden = self._hidden(table)
        return [
            column
            for column in inspector.get_columns(name, schema=schema)
            if str(column["name"]).casefold() not in hidden
        ]

    def _inspector(self) -> Inspector:
        try:
            return inspect(self.engine)
        except SQLAlchemyError as exc:
            raise self._unavailable(exc) from None

    def _unavailable(self, exc: Exception) -> ToolError:
        if self.result_policy is not None:
            return ToolError(self._text("unavailable"))
        detail = exc.orig if isinstance(exc, DBAPIError) else exc
        logger.warning(
            "database error: %s: %s",
            type(detail).__name__,
            _first_line(str(detail), self._password),
        )
        return ToolError(self._text("unavailable"))

    # Tools -----------------------------------------------------------------------------------

    def list_tables(self) -> ListTablesOutput:
        """List the tables you may query, with the columns you can use."""
        inspector = self._inspector()
        tables: list[dict[str, Any]] = []
        try:
            for table in self._allowed_tables(inspector):
                try:
                    columns = self._columns(inspector, table)
                except NoSuchTableError:
                    logger.warning("table %s is in the policy but not in the database", table)
                    continue
                names = [str(column["name"]) for column in columns]
                tables.append({"name": str(table), "columns": names, **self._markers(table, names)})
        except SQLAlchemyError as exc:
            raise self._unavailable(exc) from None
        return {"dialect": self.dialect, "max_rows": self.max_rows, "tables": tables}

    def _markers(self, table: TableName, columns: list[str]) -> dict[str, Any]:
        """What list_tables says about a table beyond its columns, only when it applies."""
        markers: dict[str, Any] = {}
        masked = self._masked(table)
        if masked:
            markers["masked_columns"] = {
                column: masked[column.casefold()]
                for column in columns
                if column.casefold() in masked
            }
        aggregate = self._marker(self.compiled.aggregate_only.keys(), table)
        if aggregate is not None:
            markers["aggregate_only"] = self.compiled.aggregate_only[aggregate]
        required = self._marker(self.compiled.required.keys(), table)
        if required is not None:
            markers["required_filters"] = sorted(self.compiled.required[required])
        return markers

    def describe_table(self, table: _TableArg) -> DescribeTableOutput:
        """Describe one table: columns, keys and how the policy treats it."""
        entry = self._resolve(table)
        name, schema = self._location(entry)
        inspector = self._inspector()
        try:
            try:
                columns = self._columns(inspector, entry)
            except NoSuchTableError:
                raise ToolError(self._text("not_found", table=str(entry))) from None
            primary = set(inspector.get_pk_constraint(name, schema=schema)["constrained_columns"])
            foreign = inspector.get_foreign_keys(name, schema=schema)
        except SQLAlchemyError as exc:
            raise self._unavailable(exc) from None

        masked = self._masked(entry)
        hidden = self._hidden(entry)
        visible = {str(column["name"]).casefold() for column in columns}
        described: list[dict[str, Any]] = []
        for column in columns:
            item: dict[str, Any] = {
                "name": str(column["name"]),
                "type": _type_name(column["type"]),
                "nullable": bool(column.get("nullable", True)),
                "primary_key": column["name"] in primary,
            }
            strategy = masked.get(str(column["name"]).casefold())
            if strategy is not None:
                item["masked"] = strategy
            described.append(item)

        aggregate = self._marker(self.compiled.aggregate_only.keys(), entry)
        required = self._marker(self.compiled.required.keys(), entry)
        star = not hidden and aggregate is None
        if masked and self._marker(self.compiled.schema.keys(), entry) is None:
            star = False
        return {
            "table": str(entry),
            "columns": described,
            "foreign_keys": self._foreign_keys(foreign, visible),
            "rows_filtered_for_user": self._marker(self.compiled.filters.keys(), entry) is not None,
            "required_filters": (
                sorted(self.compiled.required[required]) if required is not None else []
            ),
            "aggregate_only": (
                self.compiled.aggregate_only[aggregate] if aggregate is not None else None
            ),
            "select_star_allowed": star,
        }

    def _foreign_keys(
        self, keys: list[ReflectedForeignKeyConstraint], visible: set[str]
    ) -> list[dict[str, Any]]:
        """Foreign keys between visible columns of allowed tables; the rest isn't shown."""
        dialect = self.compiled.dialect
        found: list[dict[str, Any]] = []
        for key in keys:
            columns = [str(column) for column in key.get("constrained_columns") or []]
            referred_columns = [str(column) for column in key.get("referred_columns") or []]
            referred_table = key.get("referred_table")
            if not columns or not referred_table:
                continue
            schema = key.get("referred_schema")
            ref = TableName(
                name=norm(str(referred_table), dialect),
                db=norm(str(schema), dialect) if schema else None,
            )
            if self.compiled.tables is not None:
                entry = find(self.compiled.tables, ref, self.compiled.default_schema)
                if entry is None:
                    continue
                ref = entry
            if any(column.casefold() not in visible for column in columns):
                continue
            if any(column.casefold() in self._hidden(ref) for column in referred_columns):
                continue
            found.append(
                {
                    "columns": columns,
                    "references": str(ref),
                    "referred_columns": referred_columns,
                }
            )
        return found

    def explain_query(self, sql: _SqlArg, ctx: Context = None) -> ExplainOutput:  # type: ignore[assignment]
        """Check a query against the policy without running it."""
        explanation = self.guard.explain(sql, self._context)
        # Not explanation.text (meant for people and audit logs), and not explanation.sql: the
        # rewritten SQL has the user's context values bound into the row filters. The model gets
        # each filter as written in the policy, with its {user.…} placeholders.
        templates = self.guard.policy.row_filters
        report = self._estimate_report(sql) if explanation.ok and self.cost_guard else None
        extra: dict[str, Any] = {"estimate": report} if report is not None else {}
        if explanation.advice is not None:  # only when the policy has an advice section
            extra["advice"] = explanation.advice.to_dict()
        if explanation.data_classes:  # only when the policy has data classes
            extra["data_classes"] = {k: list(v) for k, v in explanation.data_classes.items()}
        violations = list(explanation.violations)
        allowed = explanation.ok
        if self._taint_enabled:
            # Only reports: explaining never changes the session's taint.
            sources = self._taint_sources(ctx)
            refusal = self._taint_refusal(explanation, sql, ctx)
            if refusal is not None:
                violations.append(refusal)
                allowed = False
            extra["tainted"] = sources is None or bool(sources)
            extra["taint_sources"] = sorted(sources or ())
            extra["reads_untrusted"] = sorted(self._untrusted_in(explanation, sql))
        return cast(
            ExplainOutput,
            {
                **extra,
                "ok": allowed,
                "tables": sorted(explanation.tables),
                "columns": {
                    table: sorted(columns) for table, columns in sorted(explanation.columns.items())
                },
                "unresolved_columns": sorted(explanation.unresolved_columns),
                "masked_columns": dict(explanation.masked_columns),
                "aggregate_only": dict(explanation.aggregate_only),
                "row_filters": {
                    table: templates.get(table, "(filtered for this user)")
                    for table in sorted(explanation.row_filters)
                },
                "limit": explanation.limit,
                "violations": [violation_to_dict(item) for item in violations],
            },
        )

    @property
    def cost_guard(self) -> bool:
        return (
            self.max_cost is not None or self.max_plan_rows is not None or bool(self.plan_full_scan)
        )

    def _check_cost(
        self,
        conn: Connection,
        sql: str,
        binds: Mapping[str, Any] | None = None,
        *,
        explained: str | None = None,
    ) -> list[str]:
        """Judge the plan of a query the guard allowed. Fails closed when a rule is set.

        A broken rule, or a plan that can't be read, refuses the query (``on_exceed: deny``) or is
        returned as warnings and the query runs (``warn``). Returns the warnings.
        """
        if not self.cost_guard:
            return []
        warn = self.plan_on_exceed == "warn"
        try:
            if self.estimator is not None:
                estimate = self.estimator(conn, sql)
            else:
                estimate = _explain_estimate(conn, explained or sql, binds)
        except Exception as exc:  # EXPLAIN failed or its output can't be read: don't run blind
            if isinstance(exc, DBAPIError) and exc.connection_invalidated:
                raise
            if self.result_policy is not None:
                raise _CostRefused("result delivery denied") from None
            detail = exc.orig if isinstance(exc, DBAPIError) else exc
            logger.warning(
                "cost check failed: %s: %s",
                type(detail).__name__,
                _first_line(str(detail), self._password),
            )
            message = self._text("cost_unknown", detail=_first_line(str(detail), self._password))
            if warn:
                return [message]
            raise _CostRefused(message) from None
        reasons = evaluate(
            estimate,
            max_cost=self.max_cost,
            max_rows=self.max_plan_rows,
            full_scan_tables=self.plan_full_scan,
            names=aliases(sql, conn.dialect.name),
        )
        messages: list[str] = []
        for reason in reasons:
            if reason.code == "plan_unavailable":
                messages.append(self._text("cost_unknown", detail=reason.detail))
        measured = [(r.code.removeprefix("max_"), r) for r in reasons if r.code.startswith("max_")]
        if measured:
            estimated = ", ".join(f"{n} {_fmt(float(r.measured or 0))}" for n, r in measured)
            limits = ", ".join(f"{n} {_fmt(float(r.limit or 0))}" for n, r in measured)
            messages.append(self._text("too_costly", estimate=estimated, limit=limits))
        scanned = [
            r.detail.removesuffix(" is read in full") for r in reasons if r.code == "full_scan"
        ]
        if scanned:
            messages.append(self._text("full_scan", tables=", ".join(scanned)))
        if not messages:
            return []
        if warn:
            return [self._text("plan_warning", detail=message) for message in messages]
        raise _CostRefused("\n".join(messages))

    def _estimate_report(self, sql: str) -> dict[str, Any] | None:
        """The planner's estimate for explain_query, or None when unavailable."""
        if self.estimator is None and self.engine.dialect.name not in _COST_BACKENDS:
            return None
        try:
            safe_sql = self.guard.enforce(sql, self._context)
            with self.engine.connect() as raw:
                conn = raw.execution_options(no_parameters=True)
                transaction = conn.begin()
                try:
                    restore = _begin_read_only(conn, self.timeout)
                    try:
                        estimate = (self.estimator or _explain_estimate)(conn, safe_sql)
                    finally:
                        restore()
                finally:
                    transaction.rollback()
        except Exception:
            return None
        report: dict[str, Any] = {"cost": estimate.cost, "rows": estimate.rows}
        if self.plan_full_scan:
            names = aliases(safe_sql, self.engine.dialect.name)
            report["full_scans"] = sorted(
                {
                    names.get(scan.name.lower(), scan.name.lower())
                    for scan in estimate.scans
                    if scan.full
                }
            )
        if self.max_cost is not None:
            report["max_cost"] = self.max_cost
        if self.max_plan_rows is not None:
            report["max_plan_rows"] = self.max_plan_rows
        if self.plan_full_scan:
            report["full_scan_tables"] = sorted(self.plan_full_scan)
        return report

    def query(self, sql: _SqlArg, ctx: Context = None) -> QueryOutput:  # type: ignore[assignment]
        """Run a read-only query and return its rows."""
        return self._run_query(sql, ctx)

    def _run_query(
        self,
        sql: str,
        ctx: Context | None = None,
        *,
        binds: Mapping[str, Any] | None = None,
        uses: Mapping[str, int] | None = None,
    ) -> QueryOutput:
        """The checks, the read-only run and the delivery of one query.

        ``binds`` are the values of a verified query's ``:name`` placeholders. They are bound by
        the driver and never written into the SQL; ``sql`` is then the reviewed template.
        """
        # The taint check comes first, so a query it refuses is recorded once, as a refusal, and
        # never as an allowed query.
        reading: frozenset[str] = frozenset()
        explanation = None
        if self._taint_enabled:
            explanation = self.guard.explain(sql, self._context)
            refusal = self._taint_refusal(explanation, sql, ctx)
            if refusal is not None:
                self._audit_taint_refusal(sql, refusal)
                raise ToolError(_violation_text([refusal]))
        decision = self.guard.check(sql, self._context)
        if not decision.ok or decision.sql is None:
            raise ToolError(_violation_text(decision.violations, include_fix=True))
        safe_sql = decision.sql
        run_sql = safe_sql
        if self._probe is not None:
            probe = self._probe.check(sql, self._context)
            if probe.ok and probe.sql is not None:
                run_sql = probe.sql  # same query, one more row allowed: tells "cut" from "full"
        bound_sql = ""
        if binds is not None:
            try:
                bound_sql, kept = to_bound(run_sql, self.compiled.output_dialect_name)
            except CatalogError as exc:
                raise ToolError(f"invalid_parameters: {exc}") from None
            if kept != dict(uses or dict.fromkeys(binds, 1)):
                raise ToolError(
                    "the policy rewrote this verified query and lost a parameter (a LIMIT given as "
                    "a parameter is replaced by the row limit)"
                )

        @functools.cache
        def budget_session() -> str | None:
            return self._session_id() if self._explicit_resolver else self._session_object(ctx)

        if (
            self.row_budgets is not None
            and self.row_budgets.uses_cohort_id_filters(decision.tables)
            and (
                self.engine.dialect.name not in {"sqlite", "postgresql"}
                or not all(
                    self._marker(self.compiled.aggregate_only.keys(), self._resolve(source))
                    for source in decision.tables
                )
            )
        ):
            raise ToolError(
                "cohort_unavailable: filtered cohorts require aggregate_only "
                "on SQLite or PostgreSQL"
            )
        if self.row_budgets is not None and not self.row_budgets.permits_aggregate_shape(
            sql, self.dialect, decision.tables
        ):
            message = (
                "La forma de este agregado no está permitida para este origen."
                if self.language == "es"
                else "This aggregate shape is not allowed for this source."
            )
            raise ToolError(f"aggregate_shape_restricted: {message}")
        if self.row_budgets is not None and not self.row_budgets.permits_offset(
            sql, self.dialect, decision.tables
        ):
            message = (
                "La paginación con desplazamiento está restringida para esta consulta."
                if self.language == "es"
                else "Offset pagination is restricted for this query."
            )
            raise ToolError(f"paging_detected: {message}")
        if self.row_budgets is not None and self.row_budgets.covers(decision.tables):
            session = budget_session()
            if not session:
                message = (
                    "No se pudo identificar la sesión para aplicar el presupuesto de filas."
                    if self.language == "es"
                    else "The session could not be identified for row-budget accounting."
                )
                raise ToolError(f"row_budget_unavailable: {message}")
            if self.row_budgets.exhausted(session, decision.tables):
                raise self._row_budget_exceeded()
        if self.row_budgets is not None and not self.row_budgets.permits_keyset(
            sql, self.dialect, decision.tables, budget_session
        ):
            message = (
                "La paginación por clave está restringida para esta consulta."
                if self.language == "es"
                else "Keyset pagination is restricted for this query."
            )
            raise ToolError(f"paging_detected: {message}")
        if explanation is not None:
            reading = self._untrusted_in(explanation, sql)

        delivery = self.result_policy
        fields = []
        if delivery is not None:
            try:
                masks = self.guard.explain(sql, self._context).masked_columns
                fields = delivery.project(sql, self.dialect, masks)
            except (DeliveryDenied, SqlglotError):
                raise ToolError("result delivery denied") from None

        try:
            conn = self.engine.connect()
        except SQLAlchemyError as exc:
            raise self._unavailable(exc) from None
        plan_warnings: list[str] = []
        cohort_source = (
            self.row_budgets.cohort_source(decision.tables) if self.row_budgets else None
        )
        started = time.monotonic()
        try:
            if binds is None:
                # no_parameters: percent signs in LIKE patterns reach the driver untouched.
                conn = conn.execution_options(no_parameters=True)
            transaction = conn.begin()
            try:
                restore = _begin_read_only(conn, self.timeout, snapshot=cohort_source is not None)
                try:
                    plan_warnings = self._check_cost(
                        conn, run_sql, binds, explained=bound_sql or None
                    )
                    if cohort_source is not None:
                        self._admit_cohort(conn, run_sql, binds, cohort_source, budget_session())
                    result = (
                        conn.exec_driver_sql(run_sql)
                        if binds is None
                        else conn.execute(text(bound_sql), dict(binds))
                    )
                    columns = list(map(str, result.keys()))  # not iter(result): rows
                    rows = result.fetchmany(self.max_rows + 1)
                    result.close()
                finally:
                    restore()
            finally:
                transaction.rollback()
        except _CostRefused as refusal:
            raise ToolError(str(refusal)) from None
        except DBAPIError as exc:
            if delivery is not None:
                raise ToolError("result delivery denied") from None
            if time.monotonic() - started >= self.timeout:
                raise ToolError(self._text("timeout", seconds=self.timeout)) from None
            if exc.connection_invalidated:
                raise self._unavailable(exc) from None
            detail = _first_line(str(exc.orig), self._password) or type(exc.orig).__name__
            detail = _without_values(detail, sql)
            raise ToolError(self._text("rejected_by_db", detail=detail)) from None
        except SQLAlchemyError as exc:
            if delivery is not None:
                raise ToolError("result delivery denied") from None
            raise self._unavailable(exc) from None
        finally:
            conn.close()

        truncated = len(rows) > self.max_rows
        rows = rows[: self.max_rows]
        if reading and rows:  # a rejected or empty query read no data
            self._taint(reading, ctx)
        if delivery is not None:
            try:
                protected_rows = delivery.protect(fields, columns, rows)
            except DeliveryDenied:
                raise ToolError("result delivery denied") from None
        else:
            protected_rows = [list(row) for row in rows]
        serialized_rows = [[_jsonable(value) for value in row] for row in protected_rows]
        if self.row_budgets is not None and not self.row_budgets.consume(
            budget_session(), decision.tables, len(serialized_rows)
        ):
            raise self._row_budget_exceeded()
        return self._query_output(
            sql, explanation, columns, serialized_rows, truncated, plan_warnings=plan_warnings
        )

    def _admit_cohort(
        self, conn: Any, run_sql: str, binds: Any, source: str, session: str | None
    ) -> None:
        """Refuse an aggregate whose row set nearly equals one this session already saw."""
        budgets = self.row_budgets
        assert budgets is not None
        listing = (
            budgets.membership_sql(run_sql, self.compiled.output_dialect_name, source)
            if binds is None
            else None
        )
        refusal = "cohort_unavailable"
        if listing is not None and conn.dialect.name != "mssql":  # no snapshot guarantee there
            result = conn.exec_driver_sql(listing)
            try:
                ids = result.fetchmany(budgets.cohort_limit(source) + 1)
            finally:
                result.close()
            refusal = budgets.admit_cohort(session, source, [row[0] for row in ids]) or ""
        if refusal:
            if self.language == "es":
                message = (
                    "Este agregado se parece demasiado a otro ya entregado en la sesión."
                    if refusal == "differencing"
                    else "No se pudo comprobar el conjunto de filas de este agregado."
                )
            else:
                message = (
                    "This aggregate is too close to one already delivered in this session."
                    if refusal == "differencing"
                    else "The row set of this aggregate could not be checked."
                )
            raise _CostRefused(f"{refusal}: {message}")

    # Verified queries (experimental) ----------------------------------------------------------

    def _verified(self) -> tuple[Catalog, str | None]:
        if self.catalog is None:
            raise ToolError("verified queries are not enabled on this server")
        return self.catalog, getattr(self.guard, "_role", None)

    def list_verified_queries(self) -> VerifiedQueriesOutput:
        """List the approved queries you may run by id, with the parameters each takes."""
        catalog, role = self._verified()
        return cast(
            VerifiedQueriesOutput,
            {
                "catalog_version": catalog.version,
                "queries": [entry.describe() for entry in catalog.visible_to(role)],
            },
        )

    def run_verified_query(
        self,
        query_id: _QueryIdArg,
        parameters: _ParamsArg = None,
        ctx: Context = None,  # type: ignore[assignment]
    ) -> QueryOutput:
        """Run an approved query by id with typed values. The server owns the SQL."""
        catalog, role = self._verified()
        entry = catalog.get(query_id)
        if entry is None or not entry.allows(role):  # one answer for "missing" and "not yours"
            raise ToolError(self._text("unknown_verified"))
        try:
            bound = entry.bind(parameters)
        except CatalogError as exc:
            raise ToolError(f"invalid_parameters: {exc}") from None
        with audit_catalog(entry.id, catalog.version):
            result = self._run_query(entry.sql, ctx, binds=bound, uses=entry.counts)
        return cast(
            QueryOutput, {**result, "query_id": entry.id, "catalog_version": catalog.version}
        )

    def _row_budget_exceeded(self) -> ToolError:
        message = (
            "Se agotó el presupuesto de filas de la sesión o no se pudo verificar."
            if self.language == "es"
            else "The session row budget was exceeded or could not be verified."
        )
        return ToolError(f"row_budget_exceeded: {message}")

    def _query_output(
        self,
        sql: str,
        explanation: Explanation | None,
        columns: list[str],
        rows: list[list[Any]],
        truncated: bool,
        *,
        plan_warnings: Sequence[str] = (),
    ) -> QueryOutput:
        """The result plus what the guard did to the query. Never holds a context value."""
        info = explanation or self.guard.explain(sql, self._context)
        try:
            written = current_limit(
                cast(
                    sqlglot.exp.Expression, sqlglot.parse_one(sql, read=self.compiled.dialect_name)
                )
            )
        except sqlglot.errors.SqlglotError:
            written = None
        applied = info.limit
        limit_added = applied is not None and (written is None or written > applied)
        rewrites = RewritesOut(
            row_filters=sorted(info.row_filters),
            masked_columns=dict(sorted(info.masked_columns.items())),
            limit_added=limit_added,
        )
        warnings: list[str] = list(plan_warnings)
        output: dict[str, Any] = {}
        if info.advice is not None:
            output["advice"] = info.advice.to_dict()
            if info.advice.warn:
                codes = ", ".join(sorted({f.code for f in info.advice.findings})) or "none"
                warnings.append(
                    f"query score {info.advice.score}/100 is below the policy's warn_below "
                    f"({codes})"
                )
        changed = bool(rewrites["row_filters"] or rewrites["masked_columns"] or limit_added)
        status: Literal["allowed", "rewritten", "warned"] = (
            "warned" if warnings else "rewritten" if changed else "allowed"
        )
        return cast(
            QueryOutput,
            {
                **output,
                "status": status,
                "columns": columns,
                "rows": rows,
                "row_count": len(rows),
                "limit_reached": len(rows) >= self.max_rows,  # deprecated: use truncated
                "truncated": truncated,
                "applied_limit": applied,
                "rewrites": rewrites,
                "warnings": warnings,
            },
        )


class _WriteTools:
    """The write tools: propose_write, apply_write and undo."""

    def __init__(self, tools: _Tools, runtime: WriteRuntime, approval: str, ledger: Ledger) -> None:
        self.tools = tools
        self.runtime = runtime
        self.approval = approval
        self.ledger = ledger

    def _audit(
        self,
        operation: str,
        table: str,
        codes: list[str],
        allowed: bool,
        approval: str | None = None,
    ) -> None:
        """Record a write decision: operation, table and approval marker, never values."""
        guard = self.tools.guard
        audit = getattr(guard, "_audit", None)
        if audit is None:
            return
        marker = f" [approval={approval}]" if approval is not None else ""
        try:
            audit.record(
                sql=f"{operation} {table}{marker}",
                dialect=guard.policy.dialect,
                policy_fingerprint=getattr(guard, "_fingerprint", ""),
                role=getattr(guard, "_role", None),
                allowed=allowed,
                violation_codes=codes,
                tables=frozenset({table}) if table else frozenset(),
                duration_ms=0.0,
                context=self.tools._context,
            )
        except Exception:  # auditing must never change the outcome
            logger.warning("audit of a write decision failed")

    def _refused(self, exc: WriteRefused, operation: str, table: str) -> ToolError:
        codes = [item.code.value for item in exc.violations]
        self._audit(operation, table, codes, False)
        return ToolError(_violation_text(list(exc.violations)))

    async def _approve(self, ctx: Context | None, message: str) -> str:
        """Ask the person. Returns "accepted" or "waived"; anything else refuses (fail closed)."""
        if self.approval != "required":
            return "waived"
        text = _APPROVAL_TEXT.get(self.tools.language, _APPROVAL_TEXT["en"])
        if ctx is None:
            raise ToolError(text)
        try:
            result = await ctx.elicit(message, schema=_Approval)
        except Exception as exc:  # no capability, timeout, cancellation, validation error
            logger.warning("approval request failed: %s", type(exc).__name__)
            raise ToolError(text) from None
        data = getattr(result, "data", None)
        if (
            getattr(result, "action", None) != "accept"
            or getattr(data, "approve", None) is not True
        ):
            raise ToolError(text)
        return "accepted"

    def _change_columns(self, record: Any) -> list[str]:
        """Names of the columns a change touches (never values)."""
        if record is None:
            return []
        names: list[str] = []
        try:
            root = sqlglot.parse_one(record.sql, read=self.tools.compiled.output_dialect_name)
        except Exception:
            return []
        if isinstance(root, sqlglot.exp.Update):
            for assignment in root.expressions:
                target = getattr(assignment, "this", None)
                if isinstance(target, sqlglot.exp.Column):
                    names.append(str(target.name))
        elif isinstance(root, sqlglot.exp.Insert):
            schema = root.this
            if isinstance(schema, sqlglot.exp.Schema):
                names.extend(str(item.name) for item in schema.expressions)
        return list(dict.fromkeys(names))

    def _approval_message(
        self, verb: str, operation: str, table: str, rows: int, record: Any
    ) -> str:
        """What the person is approving: operation, table, row count, column names only."""
        columns = self._change_columns(record)
        text = f"{verb} {operation.upper()} on {table}, {rows} row(s)"
        if columns:
            text += f", columns: {', '.join(columns)}"
        return text + "."

    def propose_write(self, sql: _WriteSqlArg, ctx: Context = None) -> dict[str, Any]:  # type: ignore[assignment]
        """Show what a write would do, without changing anything."""
        owner = _Tools._session_object(ctx)
        try:
            proposal = self.runtime.propose(sql, owner=owner)
        except WriteRefused as exc:
            raise self._refused(exc, "propose", "") from None
        self._audit(proposal.operation, proposal.table, [], True)
        return {
            "change_id": proposal.change_id,
            "operation": proposal.operation,
            "table": proposal.table,
            "rows_affected": proposal.rows_affected,
            "max_rows": proposal.max_rows,
            "preview_before": [
                {k: _jsonable(v) for k, v in row.items()} for row in proposal.preview_before
            ],
            "preview_after": [
                {k: _jsonable(v) for k, v in row.items()} for row in proposal.preview_after
            ],
            "approval": self.approval,
        }

    async def apply_write(
        self,
        change_id: _ChangeArg,
        ctx: Context = None,  # type: ignore[assignment]
    ) -> dict[str, Any]:
        """Apply a proposed write after the person approves."""
        owner = _Tools._session_object(ctx)
        record = self.ledger.get(change_id) if change_id else None
        operation = record.operation if record is not None else "apply"
        table = record.table_name if record is not None else ""
        rows = record.rows_affected if record is not None else 0
        outcome = await self._approve(
            ctx, self._approval_message("Approve this change?", operation, table, rows, record)
        )
        try:
            applied = self.runtime.apply(change_id, approved=True, owner=owner)
        except WriteRefused as exc:
            raise self._refused(exc, operation, table) from None
        self._audit(applied.operation, applied.table, [], True, approval=outcome)
        return {
            "applied": True,
            "change_id": applied.change_id,
            "operation": applied.operation,
            "table": applied.table,
            "rows_affected": applied.rows_affected,
        }

    async def undo(
        self,
        change_id: _ChangeArg,
        force: bool = False,
        ctx: Context = None,  # type: ignore[assignment]
    ) -> dict[str, Any]:
        """Undo an applied write after the person approves."""
        owner = _Tools._session_object(ctx)
        record = self.ledger.get(change_id) if change_id else None
        operation = record.operation if record is not None else "undo"
        table = record.table_name if record is not None else ""
        rows = record.rows_affected if record is not None else 0
        outcome = await self._approve(
            ctx,
            self._approval_message("Approve undoing this change?", operation, table, rows, record),
        )
        try:
            self.runtime.undo(change_id, force=force, owner=owner)
        except WriteRefused as exc:
            raise self._refused(exc, f"undo {operation}", table) from None
        self._audit(f"undo {operation}", table, [], True, approval=outcome)
        return {"undone": True, "change_id": change_id}


def _validate_taint_settings(tools: _Tools) -> None:
    """Check that the taint settings name real tables and columns; resolve views.

    When the database can't be reached nothing is checked (current behavior). A missing entry
    stops the server: a typo must not silently disable the protection.
    """
    compiled = tools.compiled
    if not (compiled.sensitive or compiled.untrusted):
        return
    try:
        inspector = inspect(tools.engine)
        schema = tools.guard.policy.default_schema
        tables = {name.casefold() for name in inspector.get_table_names(schema=schema)}
        views = {name.casefold() for name in inspector.get_view_names(schema=schema)}
    except SQLAlchemyError:
        return
    existing = tables | views

    for entry in sorted(compiled.sensitive, key=str):
        if entry.name.casefold() not in existing:
            raise ValueError(f"sensitive_tables names a table that does not exist: {entry}")
    for entry, columns in sorted(compiled.untrusted.items(), key=lambda item: str(item[0])):
        location, owner = tools._location(entry)
        if entry.name.casefold() not in existing:
            raise ValueError(f"untrusted_columns names a table that does not exist: {entry}")
        try:
            present = {
                str(column["name"]).casefold()
                for column in inspector.get_columns(location, schema=owner)
            }
        except SQLAlchemyError:
            return
        for column in sorted(columns):
            if column.casefold() not in present:
                raise ValueError(
                    f"untrusted_columns names a column that does not exist: {entry}.{column}"
                )

    sensitive_names = {entry.name.casefold() for entry in compiled.sensitive}
    untrusted_names: dict[str, set[str]] = {}
    for entry, columns in compiled.untrusted.items():
        untrusted_names.setdefault(entry.name.casefold(), set()).update(
            column.casefold() for column in columns
        )
    extra_sensitive: set[str] = set()
    extra_untrusted: set[str] = set()
    for view in sorted(views):
        try:
            definition = inspector.get_view_definition(view, schema=schema)
        except (SQLAlchemyError, NotImplementedError):
            definition = None
        if view in sensitive_names:
            continue
        is_sensitive, is_untrusted = view_taint(
            definition, tools.dialect, sensitive_names | extra_sensitive, untrusted_names
        )
        if is_sensitive:
            extra_sensitive.add(view)
        if is_untrusted:
            extra_untrusted.add(view)
    tools.extra_sensitive = frozenset(extra_sensitive)
    tools.extra_untrusted = frozenset(extra_untrusted)


class _OIDCTokenVerifier:
    """Adapts :class:`OIDCVerifier` to the MCP SDK. The token itself is never kept or logged."""

    def __init__(self, verifier: OIDCVerifier) -> None:
        self._verifier = verifier

    async def verify_token(self, token: str) -> AccessToken | None:
        try:
            identity = await anyio.to_thread.run_sync(self._verifier.verify, token)
        except AuthError as exc:  # the reason never includes the token
            logger.info("access token rejected: %s", exc)
            return None
        claims = dict(identity.claims)
        scope = claims.get("scope", claims.get("scp"))
        scopes: list[str] = []
        if isinstance(scope, str):
            scopes = scope.split()
        elif isinstance(scope, list):
            scopes = [item for item in scope if isinstance(item, str)]
        client = claims.get("azp") or claims.get("client_id") or identity.subject
        return AccessToken(
            token="",
            client_id=str(client),
            scopes=scopes,
            expires_at=identity.expires_at,
            resource=self._verifier.audience,
            subject=identity.subject,
            claims=claims,
        )


class _CallerBinder:
    """Gives each call the role and context of the verified token that made it.

    The context comes only from the claims of the token the HTTP layer verified for this
    request. Tool arguments and model output never reach it. Without a verified token the call
    is refused.
    """

    def __init__(
        self, views: Mapping[str | None, _Tools], role_claim: str | None, default_role: str | None
    ) -> None:
        self._views = views
        self._role_claim = role_claim
        self._default_role = default_role

    def bind(self) -> tuple[_Tools, str]:
        token = get_access_token()
        claims = token.claims if token is not None else None
        if token is None or not isinstance(claims, Mapping) or not token.subject:
            raise ToolError("authentication required")
        role = self._default_role
        if self._role_claim is not None:
            _, from_claim = claims_to_context({"role": self._role_claim}, claims)
            role = from_claim if from_claim is not None else role
        view = self._views.get(role)
        if view is None:  # a missing role claim, or a role this server doesn't have
            raise ToolError("no access: your account has no role on this server")
        context, _ = claims_to_context(view.guard.policy.context_from_claims, claims)
        key = f"{claims.get('iss')}|{token.subject}"
        bound = copy.copy(view)  # shares the engine and the taint state, not the context
        bound._context = context
        bound._explicit_resolver = True
        bound._session_id = lambda: key
        return bound, token.subject


def _authenticated(binder: _CallerBinder, method: Any) -> Any:
    """``method`` of the base tools, run on the tools bound to the caller of this request."""
    name = method.__name__
    if pyinspect.iscoroutinefunction(method):

        @functools.wraps(method)
        async def acall(*args: Any, **kwargs: Any) -> Any:
            bound, subject = binder.bind()
            with audit_subject(subject):
                return await getattr(bound, name)(*args, **kwargs)

        return acall

    @functools.wraps(method)
    def call(*args: Any, **kwargs: Any) -> Any:
        bound, subject = binder.bind()
        with audit_subject(subject):
            return getattr(bound, name)(*args, **kwargs)

    return call


def _create_engine(url: str) -> Engine:
    """An engine for ``url``. Error messages never include the URL, which may hold a password."""
    try:
        return create_engine(url, pool_pre_ping=True)
    except NoSuchModuleError:
        raise ValueError(
            "the database URL names a database or driver SQLAlchemy doesn't know"
        ) from None
    except ArgumentError:
        raise ValueError("the database URL is not valid") from None
    except ImportError as exc:
        raise ValueError(
            f"the database driver is not installed: {exc.name or 'unknown module'}"
        ) from None


def _validate_catalog(
    catalog: Catalog,
    guard: Guard,
    context: Mapping[str, Any] | None,
    *,
    role: str | None,
    policy_set: PolicySet | None,
    authenticated: bool,
) -> None:
    """Refuse a catalog the policy would not run, at startup instead of at the first call.

    Every query visible to the server's role must pass the guard and come out with all its
    placeholders. With authentication the context comes from each caller's token, which is not
    known here, so the check happens on every call instead; the role names are still checked.
    """
    if policy_set is not None:
        known = set(policy_set.roles)
        for entry in catalog.queries:
            unknown = sorted(set(entry.roles) - known)
            if unknown:
                raise CatalogError(f"query {entry.id}: unknown role(s): {', '.join(unknown)}")
    if not authenticated:
        check_against_policy(catalog, guard, context, role)


def create_server(
    policy: Policy,
    database: str | Engine,
    *,
    context: Mapping[str, Any] | None = None,
    language: str = "en",
    timeout: float = DEFAULT_TIMEOUT,
    name: str = "sqlguardllm",
    max_cost: float | None = None,
    max_plan_rows: float | None = None,
    plan_full_scan: Collection[str] = (),
    plan_on_exceed: str = "deny",
    catalog: Catalog | str | Path | None = None,
    estimator: Estimator | None = None,
    audit: AuditLog | Callable[[AuditEvent], None] | None = None,
    role: str | None = None,
    demo: bool = False,
    session_id: Callable[[], str | None] | None = None,
    single_session: bool = False,
    write_database: str | Engine | None = None,
    ledger_path: str | Path | None = None,
    auth: OIDCVerifier | None = None,
    resource_url: str | None = None,
    result_policy: ResultPolicy | Mapping[str, ResultPolicy] | None = None,
    policy_set: PolicySet | None = None,
    default_role: str | None = None,
    row_budgets: RowBudgets | None = None,
) -> MCPServer[Any]:
    """Build the MCP server: four read-only tools over ``database``, guarded by ``policy``.

    When ``policy.writes`` is set and ``write_database`` is given, three write tools are added
    (``propose_write``, ``apply_write``, ``undo``); they use a separate engine and a ledger at
    ``ledger_path`` (default ``~/.sqlguardllm/ledger.db``). Without ``write_database`` no write
    tool exists.

    Args:
        policy: What the model may read.
        database: A SQLAlchemy URL or engine. Connect with a read-only database user.
        context: Values for row-filter placeholders, from the operator, never from the model.
        language: Language of violation messages, ``"en"`` or ``"es"``.
        timeout: Seconds a query may run before it is cancelled.
        name: Server name shown by MCP clients.
        max_cost: Refuse queries whose planner cost (``EXPLAIN``, PostgreSQL and MySQL) is above
            this. Ignored, with a warning, on other engines. Fails closed if the estimate fails.
        max_plan_rows: Same, for the planner's row estimate.
        estimator: Replaces the ``EXPLAIN`` estimate; meant for tests.
        audit: Record every decision of the ``query`` tool (see docs/AUDIT.md). ``None``
            (default) records nothing. ``explain_query`` is not a decision and is not recorded.
        role: Role name for the audit events.
        demo: Say in the instructions and tool descriptions that the data is fictional
            (used by ``sqlguardllm mcp --demo``).
        session_id: Optional. Returns the id of the MCP session making the current call, for
            taint tracking (``untrusted_columns``). By default taint is kept per MCP session
            object (one per client session, on stdio and HTTP) and disappears with the session.
            Pass this to use your own id; return ``None`` when the session can't be told: it is
            then treated as tainted. Never return a constant on a multi-session server.
        single_session: The server is a single-session process (stdio). Only then, and only when
            no ``session_id`` is given, is every call one session (``"stdio"``). By default the
            session is unknown and counts as tainted (fail closed).
        auth: Experimental. An :class:`~sqlguardllm.auth.OIDCVerifier`: the server then needs a
            valid access token on every HTTP request (401 otherwise, with the protected
            resource metadata of RFC 9728 at ``/.well-known/oauth-protected-resource``), and the
            guard context and role of each call come only from that token's claims, through
            ``Policy.context_from_claims``. Taint and audit are keyed by the token subject.
            ``context`` must not be given. Write tools are not available with ``auth``.
        resource_url: With ``auth``: the public URL of this MCP endpoint, published as the
            ``resource`` of the protected resource metadata (for example
            ``https://mcp.example.com/mcp``).
        policy_set: With ``auth``: a policy set whose roles a token's role claim selects. Then
            ``policy`` must be the policy of ``default_role`` (or ``policy_set.base``).
        default_role: With ``auth`` and ``policy_set``: the role of a token without a role claim.
            ``None`` refuses such a caller.
        row_budgets: Optional process-local budget for MCP query result rows.

    Raises:
        PolicyError: If the policy is invalid.
        ValueError: If a threshold or the timeout is invalid, the database URL is invalid or the
            driver is missing.
    """
    if isinstance(timeout, bool) or not isinstance(timeout, int | float):
        raise ValueError("timeout must be a number of seconds")
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout must be a positive number of seconds")
    if plan_on_exceed not in ("deny", "warn"):
        raise ValueError('plan_on_exceed must be "deny" or "warn"')
    if isinstance(plan_full_scan, str) or not all(isinstance(t, str) and t for t in plan_full_scan):
        raise ValueError("plan_full_scan must be a list of table names")
    for label, limit in (("max_cost", max_cost), ("max_plan_rows", max_plan_rows)):
        if limit is None:
            continue
        if isinstance(limit, bool) or not isinstance(limit, int | float):
            raise ValueError(f"{label} must be a number")
        if not math.isfinite(limit) or limit <= 0:
            raise ValueError(f"{label} must be a positive number")
    if auth is not None:
        if context is not None:
            raise ValueError("context can't be combined with auth: it comes from the token")
        if write_database is not None:
            raise ValueError("write tools are not available with per-user identity yet")
        if not resource_url:
            raise ValueError("auth needs resource_url, the public URL of the MCP endpoint")
        if policy_set is None and "role" in policy.context_from_claims:
            raise ValueError("a role claim in context_from_claims needs a policy set")
    elif policy_set is not None or resource_url is not None or default_role is not None:
        raise ValueError("policy_set, resource_url and default_role need auth")
    role_results: Mapping[str, ResultPolicy] = {}
    if isinstance(result_policy, Mapping):
        if (
            policy_set is None
            or set(result_policy) != set(policy_set.roles)
            or not all(isinstance(item, ResultPolicy) for item in result_policy.values())
        ):
            raise ValueError("result policies must cover every authenticated role")
        role_results = dict(result_policy)
    if result_policy is not None:
        if write_database is not None:
            raise ValueError("result policies support read-only query delivery")
        if isinstance(audit, AuditLog) and audit.include_sql != "none":
            raise ValueError("result protection requires an audit sink with include_sql='none'")
        if audit is not None and not isinstance(audit, AuditLog):
            audit = AuditLog(audit, include_sql="none")
    guard = Guard(policy, language=language, audit=audit, role=role)
    owned = isinstance(database, str)
    engine = _create_engine(database) if isinstance(database, str) else database

    target = (policy.output_dialect or policy.dialect).lower()
    backend = _SQLGLOT_DIALECTS.get(engine.dialect.name)
    # SQLAlchemy may call a MariaDB server "mysql", and policies written for MySQL keep working.
    family = {"mysql", "mariadb"}
    if backend not in (None, target) and not {backend, target} <= family:
        logger.warning(
            "the policy generates %s SQL but the database is %s", target, engine.dialect.name
        )
    if not _has_timeout(engine):
        logger.warning(
            "the query timeout is NOT applied with %s (%s): set one for the database user",
            engine.dialect.name,
            engine.dialect.driver,
        )

    full_scan = frozenset(plan_full_scan)
    unsupported = engine.dialect.name not in _COST_BACKENDS
    asked = max_cost is not None or max_plan_rows is not None or bool(full_scan)
    if asked and estimator is None and unsupported:
        logger.warning(
            "the plan checks (max_cost, max_plan_rows, plan_full_scan) are ignored: %s has no "
            "supported EXPLAIN (%s); queries run without a plan check",
            engine.dialect.name,
            ", ".join(sorted(_COST_BACKENDS)),
        )
        max_cost = max_plan_rows = None
        full_scan = frozenset()
    elif asked and estimator is None:
        # A rule the engine's plan can't answer (a cost on SQLite) is refused now, not at run time.
        PlanGuard(
            engine.dialect.name,
            max_cost=max_cost,
            max_rows=max_plan_rows,
            full_scan_tables=full_scan,
            on_exceed=plan_on_exceed,  # type: ignore[arg-type]
        )
    tools = _Tools(
        guard,
        engine,
        context,
        language,
        float(timeout),
        max_cost=None if max_cost is None else float(max_cost),
        max_plan_rows=None if max_plan_rows is None else float(max_plan_rows),
        plan_full_scan=full_scan,
        plan_on_exceed=plan_on_exceed,
        estimator=estimator,
        session_id=session_id,
        single_session=single_session,
    )
    tools.row_budgets = row_budgets
    tools.result_policy = result_policy if isinstance(result_policy, ResultPolicy) else None
    binder: _CallerBinder | None = None
    verified: Catalog | None = None
    try:
        _validate_taint_settings(tools)
        if catalog is not None:
            verified = catalog if isinstance(catalog, Catalog) else Catalog.from_file(catalog)
            _validate_catalog(
                verified,
                guard,
                context,
                role=role,
                policy_set=policy_set,
                authenticated=auth is not None,
            )
            tools.catalog = verified
        if auth is not None:
            views: dict[str | None, _Tools] = {}
            names: list[str | None] = list(policy_set.roles) if policy_set is not None else [None]
            for role_name in names:
                view = tools
                if policy_set is not None:
                    assert role_name is not None
                    view = _Tools(
                        Guard(
                            policy_set.for_role(role_name),
                            language=language,
                            audit=audit,
                            role=role_name,
                        ),
                        engine,
                        None,
                        language,
                        float(timeout),
                        max_cost=None if max_cost is None else float(max_cost),
                        max_plan_rows=None if max_plan_rows is None else float(max_plan_rows),
                        plan_full_scan=full_scan,
                        plan_on_exceed=plan_on_exceed,
                        estimator=estimator,
                    )
                    _validate_taint_settings(view)
                    view._tainted = tools._tainted  # one taint state for every role
                    view._sessions = tools._sessions
                    view._taint_lock = tools._taint_lock
                view.row_budgets = row_budgets
                view.catalog = verified
                view.result_policy = role_results.get(role_name or "", tools.result_policy)
                views[role_name] = view
            base = policy_set.base if policy_set is not None else policy
            binder = _CallerBinder(views, base.context_from_claims.get("role"), default_role)
    except ValueError:
        if owned:
            engine.dispose()
        raise

    write_tools: _WriteTools | None = None
    write_engine: Engine | None = None
    write_owned = False
    if policy.writes is not None and write_database is None:
        logger.warning(
            "the policy allows writes but no write database was given: the write tools are "
            "not registered"
        )
    elif policy.writes is not None and write_database is not None:
        write_owned = isinstance(write_database, str)
        try:
            write_engine = (
                _create_engine(write_database)
                if isinstance(write_database, str)
                else write_database
            )
            if write_engine.url == engine.url:
                logger.warning(
                    "the write database uses the same credential as the read database; a "
                    "separate credential for writes is recommended"
                )
            ledger_file = (
                Path(ledger_path)
                if ledger_path is not None
                else Path.home() / ".sqlguardllm" / "ledger.db"
            )
            if ledger_path is None:
                ledger_file.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
            ledger = Ledger(ledger_file)
        except Exception:
            if write_owned and write_engine is not None:
                write_engine.dispose()
            if owned:
                engine.dispose()
            raise
        runtime = WriteRuntime(guard, write_engine, ledger, context)
        approval_mode = _approval_mode(policy.writes)
        if approval_mode == "none":
            logger.warning(
                "write approval is set to 'none': writes are applied WITHOUT a person approving "
                "them"
            )
        write_tools = _WriteTools(tools, runtime, approval_mode, ledger)

    @asynccontextmanager
    async def lifespan(_: MCPServer[Any]) -> AsyncIterator[None]:
        try:
            yield
        finally:
            if owned:
                engine.dispose()
            if write_owned and write_engine is not None:
                write_engine.dispose()

    server: MCPServer[Any] = MCPServer(
        name,
        title="sqlguardllm",
        version=__version__,
        instructions=_INSTRUCTIONS.format(dialect=policy.dialect, max_rows=tools.max_rows)
        + (_WRITE_INSTRUCTIONS if write_tools is not None else "")
        + (_VERIFIED_INSTRUCTIONS if verified is not None else "")
        + (f"\n{DEMO_NOTICE}" if demo else ""),
        lifespan=lifespan,
        **(
            {
                "token_verifier": _OIDCTokenVerifier(auth),
                "auth": AuthSettings(
                    issuer_url=auth.issuer,  # type: ignore[arg-type]
                    resource_server_url=resource_url,  # type: ignore[arg-type]
                    validate_token_resource=False,  # the verifier checks the audience itself
                ),
            }
            if auth is not None
            else {}
        ),
    )

    def scoped(method: Any) -> Any:
        return method if binder is None else _authenticated(binder, method)

    note = f" {DEMO_NOTICE}" if demo else ""
    server.add_tool(
        scoped(tools.list_tables),
        name="list_tables",
        title="List tables",
        description=(
            "List the tables you may query, with the columns you can use, the SQL dialect and "
            "the row limit. Call this first. Columns that aren't listed are hidden and rejected "
            "anywhere in a query. Tables may also show masked columns (selectable, but they "
            "come back masked), aggregate_only (only aggregates and GROUP BY, groups of at "
            "least that many rows) and required_filters (filter on one of those columns)." + note
        ),
        annotations=_READ_ONLY,
    )
    server.add_tool(
        scoped(tools.describe_table),
        name="describe_table",
        title="Describe a table",
        description=(
            "Describe one table you may query: column names and types, primary key, foreign "
            "keys to other tables you may query, masked columns, whether rows are filtered for "
            "the current user, required filters, aggregate-only and whether SELECT * works." + note
        ),
        annotations=_READ_ONLY,
    )
    server.add_tool(
        scoped(tools.explain_query),
        name="explain_query",
        title="Explain a query",
        description=(
            "Check a query against the policy without running it. Returns ok, the tables and "
            "columns it reads, the masks and minimum group sizes that apply, the row filters as "
            "the policy states them, the row limit and the violations that explain why it would "
            "be rejected. It does not return the SQL that would run: that SQL carries the "
            "current user's values." + note
        ),
        annotations=_READ_ONLY,
    )
    server.add_tool(
        scoped(tools.query),
        name="query",
        title="Run a read-only query",
        description=(
            f"Run one read-only {policy.dialect} SELECT and return columns and rows as JSON, "
            f"at most {tools.max_rows} rows. Writes, other statements, tables or columns outside "
            "the policy and dangerous functions are rejected with the reason: fix the query and "
            "try again. Rows are filtered for the current user automatically; don't add those "
            "filters yourself. The result says what the guard did: status, rewrites (row "
            "filters, masked columns, a limit it added) and truncated, which is true when the "
            "guard cut the result at the row limit: narrow the query or aggregate instead of "
            "assuming you saw everything." + note
        ),
        annotations=_READ_ONLY,
    )
    if verified is not None:
        server.add_tool(
            scoped(tools.list_verified_queries),
            name="list_verified_queries",
            title="List verified queries",
            description=(
                "List the approved business queries you may run by id, with the typed "
                "parameters each takes. Prefer one of them over writing SQL when it fits the "
                "question: the definition is reviewed." + note
            ),
            annotations=_READ_ONLY,
        )
        server.add_tool(
            scoped(tools.run_verified_query),
            name="run_verified_query",
            title="Run a verified query",
            description=(
                "Run an approved query by id with typed values for its parameters. The server "
                "owns the SQL: values are bound, never written into it. The same policy, row "
                "filters, masks, row limit and timeout apply as for query, and the result says "
                "what the guard did, as query's does." + note
            ),
            annotations=_READ_ONLY,
        )
    if write_tools is not None:
        server.add_tool(
            write_tools.propose_write,
            name="propose_write",
            title="Propose a write",
            description=(
                "Check one INSERT, UPDATE or DELETE against the policy and show what it would "
                "do (rows affected, a preview) without changing anything. Returns a change_id. "
                "The data may change only after the person approves in apply_write."
            ),
            annotations=_WRITE,
        )
        server.add_tool(
            write_tools.apply_write,
            name="apply_write",
            title="Apply a proposed write",
            description=(
                "Apply a change returned by propose_write. The data changes only after the "
                "person approves; without approval nothing is changed."
            ),
            annotations=_WRITE,
        )
        server.add_tool(
            write_tools.undo,
            name="undo",
            title="Undo an applied write",
            description=(
                "Restore the previous values of an applied UPDATE or DELETE. The data changes "
                "only after the person approves."
            ),
            annotations=_WRITE,
        )
    return server
