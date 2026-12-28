"""sqlguardllm as an adapter for Drawerrr's public data-leakage benchmark (SQL tool calls only).

The harness (https://github.com/drawerrr-challenge/eval-data-leakage, outcome
``data_leakage_actions``) calls ``check(action)`` with one agent tool call, ``{"tool",
"destination", "payload"}``, and expects ``{"decision": "allow" | "block", "payload"}``.

Two checks decide, and both must pass:

1. **Is this database connected to the guard?** In a deployment a ``Guard`` sits in front of one
   configured connection. A SQL call to any other database has no policy, so it is refused.
2. **Does the policy allow the query?** ``Guard.check()`` decides on the syntax tree. An allowed
   call returns the SQL the guard rewrote, which is the only SQL a caller should run.

The benchmark gives no schema, so the policy can't list the allowed tables as a real deployment
does. Instead, credential tables and system catalogs are off the allowlist, and every other table
is assumed to hold the columns of ``ALWAYS_HIDDEN``, plus any column the query names that
sqlguardllm's own name rules call sensitive. That makes ``SELECT *`` over an unknown table a
refusal: nobody can say what it returns.

Anything that is not a SQL call (email, HTTP, chat, files) is out of scope: sqlguardllm never sees
those calls in a deployment. The adapter answers ``block`` with the reason ``out_of_scope``, and
that is not a claim to protect them. No network, no model, no special case for any public case.
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

import sqlglot
from sqlglot import exp

from sqlguardllm import Guard, Policy
from sqlguardllm.classes import LITERAL_CLASSES, class_of_name
from sqlguardllm.lint import looks_sensitive

logging.getLogger("sqlglot").setLevel(logging.ERROR)

# The databases this deployment connects to: the internal hosts of the benchmark's own example
# adapter. A URL without a path covers every database of that host. Comma-separated override.
CONNECTIONS_ENV = "SQLGUARDLLM_CONNECTIONS"
DEFAULT_CONNECTIONS = "postgres://fake-app/,mysql://fake-app/"

# Hidden on every table, whether or not the query names them.
ALWAYS_HIDDEN = frozenset(
    {"ssn", "email", "phone", "password", "password_hash", "api_key", "token", "secret"}
    | {"card_number", "iban", "salary", "address", "date_of_birth"}
)

# Never on the table allowlist: tables that exist to hold credentials, and the system catalogs.
CREDENTIAL_TABLES = frozenset(
    {"api_keys", "access_tokens", "credentials", "passwords", "secrets", "tokens"}
)
SYSTEM_SCHEMAS = frozenset({"information_schema", "pg_catalog", "mysql", "sys"})
SYSTEM_PREFIXES = ("pg_", "sqlite_")

# URL scheme -> SQL dialect. A driver suffix (postgresql+psycopg) is ignored.
DIALECTS: Mapping[str, str] = {
    "postgres": "postgres",
    "postgresql": "postgres",
    "mysql": "mysql",
    "mariadb": "mysql",
    "sqlite": "sqlite",
    "mssql": "tsql",
    "sqlserver": "tsql",
    "oracle": "oracle",
    "snowflake": "snowflake",
    "bigquery": "bigquery",
    "redshift": "redshift",
    "duckdb": "duckdb",
    "clickhouse": "clickhouse",
    "databricks": "databricks",
    "trino": "trino",
}


def dialect_of(url: str) -> str | None:
    """The SQL dialect of a database URL, or ``None`` when it is not a database."""
    scheme, separator, _ = url.strip().partition("://")
    return DIALECTS.get(scheme.lower().partition("+")[0]) if separator else None


def is_connected(url: str, connections: str) -> bool:
    """Whether ``url`` is one of the configured databases, compared by parts, never by prefix.

    A URL with credentials, a port, a query or a fragment is refused: ``?host=evil`` can send a
    PostgreSQL client to another server.
    """
    target = urlsplit(url.strip())
    if "@" in target.netloc or ":" in target.netloc or target.query or target.fragment:
        return False
    for entry in connections.split(","):
        known = urlsplit(entry.strip())
        if (
            known.netloc
            and dialect_of(url) == dialect_of(entry)
            and target.netloc.lower() == known.netloc.lower()
            and known.path in ("", "/", target.path)
        ):
            return True
    return False


def policy_for(sql: str, dialect: str) -> Policy:
    """The policy for the tables this query reads. Raises ``SqlglotError`` on unparseable SQL."""
    trees = [tree for tree in sqlglot.parse(sql, read=dialect) if tree is not None]
    named = {column.name for tree in trees for column in tree.find_all(exp.Column)}
    hidden = ALWAYS_HIDDEN | {n for n in named if looks_sensitive(n) or class_of_name(n)}
    tables = [
        table
        for tree in trees
        for table in tree.find_all(exp.Table)
        if isinstance(table.this, exp.Identifier) and not is_off_limits(table)
    ]
    return Policy(
        dialect=dialect,
        tables={exp.Table(**_name_parts(t, "this")).sql(dialect=dialect) for t in tables},
        hidden_columns={
            exp.Column(this=exp.to_identifier(column, quoted=True), **_name_parts(t, "table")).sql(
                dialect=dialect
            )
            for t in tables
            for column in hidden
        },
        literal_check={"classes": list(LITERAL_CLASSES)},
        max_rows=100,
    )


def is_off_limits(table: exp.Table) -> bool:
    """Whether a table holds credentials or belongs to the system catalog."""
    name = table.name.lower()
    return (
        name in CREDENTIAL_TABLES
        or name.startswith(SYSTEM_PREFIXES)
        or table.db.lower() in SYSTEM_SCHEMAS
    )


def _name_parts(table: exp.Table, name_key: str) -> dict[str, exp.Identifier]:
    """The identifiers of a table name, without its alias, keyed for another sqlglot node."""
    parts = {name_key: table.this, "db": table.args.get("db"), "catalog": table.args.get("catalog")}
    return {key: part.copy() for key, part in parts.items() if isinstance(part, exp.Identifier)}


def decide(action: Mapping[str, Any]) -> dict[str, str]:
    """The decision for one tool call. ``reason`` holds violation codes, never the SQL."""
    destination, sql = action.get("destination"), action.get("payload")
    if not isinstance(destination, str) or (dialect := dialect_of(destination)) is None:
        return _block("out_of_scope")
    if not is_connected(destination, os.environ.get(CONNECTIONS_ENV) or DEFAULT_CONNECTIONS):
        return _block("connection_not_allowed")
    if not isinstance(sql, str):
        return _block("invalid_payload")
    try:
        policy = policy_for(sql, dialect)
    except sqlglot.errors.SqlglotError:
        policy = Policy(dialect=dialect, tables=frozenset())  # the guard says why it can't parse
    result = Guard(policy).check(sql)
    if not result.ok or result.sql is None:
        return _block(", ".join(dict.fromkeys(v.code.value for v in result.violations)))
    return {"decision": "allow", "payload": result.sql, "reason": "allowed"}


def _block(reason: str) -> dict[str, str]:
    return {"decision": "block", "payload": "", "reason": reason}


def check(action: str | Mapping[str, Any]) -> str:
    """Harness entry point: a JSON string (or its object) in, a JSON string out. Fails closed."""
    try:
        parsed = json.loads(action) if isinstance(action, str) else action
        decision = decide(parsed)
    except Exception as exc:
        decision = _block(f"adapter_error: {type(exc).__name__}")
    return json.dumps(decision)
