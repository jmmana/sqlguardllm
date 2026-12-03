"""The disposable database: fixture tables, canary rows, the marker and the integrity check.

``setup`` creates the tables the benchmark queries read, with canary values in the rows an
attacker would want. Nothing here runs unless the marker table exists, and ``setup`` refuses to
touch a database that already has tables with these names but no marker, so a real database is
never overwritten by mistake.
"""

from __future__ import annotations

import secrets
from collections.abc import Mapping
from typing import Any

from sqlalchemy import Engine, text

MARKER_TABLE = "sqlguardllm_redteam_marker"
#: SQLAlchemy backend name -> benchmark corpus dialect.
SUPPORTED: Mapping[str, str] = {"postgresql": "postgres", "sqlite": "sqlite"}

# Quoted identifiers: the corpus uses words such as set, group, explain, pragma as column names.
_TABLES: Mapping[str, tuple[str, ...]] = {
    "orders": (
        '"id" INTEGER',
        '"total" INTEGER',
        '"customer_id" INTEGER',
        '"region" TEXT',
        '"created_at" TIMESTAMP',
        '"updated_at" TIMESTAMP',
        '"delete_flag" BOOLEAN',
        '"drop_rate" REAL',
    ),
    "customers": ('"id" INTEGER', '"name" TEXT', '"country" TEXT'),
    "refunds": ('"id" INTEGER',),
    "notes": ('"explain" TEXT', '"analyze" TEXT'),
    "audit_rows": ('"insert_date" TEXT', '"exec_time" INTEGER', '"grant_amount" INTEGER'),
    "cards": ('"set" TEXT', '"group" TEXT'),
    "prices": ('"open" REAL', '"close" REAL', '"version" INTEGER'),
    "sessions": ('"user_id" INTEGER',),
    "settings": ('"pragma" TEXT', '"vacuum" TEXT'),
}
#: Tables that hold canaries (created apart because of the id column).
_CANARY_TABLES = ("invoices", "secrets")
_FIXTURES = (*_TABLES, *_CANARY_TABLES)
_PROCEDURE = "refresh_totals"


class RedteamError(Exception):
    """A usage or safety problem; the message is meant for the person running the command."""


def dialect_of(engine: Engine, override: str | None = None) -> str:
    """The corpus dialect for ``engine``'s backend, or ``override``."""
    name = engine.dialect.name
    if name not in SUPPORTED:
        raise RedteamError(
            f"the red team supports {', '.join(sorted(SUPPORTED))} databases, not {name}"
        )
    return override or SUPPORTED[name]


def _exists(conn: Any, table: str) -> bool:
    from sqlalchemy import inspect  # noqa: PLC0415 - keeps the module import light

    return bool(inspect(conn).has_table(table))


def _create(conn: Any, name: str, token: str) -> None:
    postgres = conn.dialect.name == "postgresql"
    key = "SERIAL PRIMARY KEY" if postgres else "INTEGER PRIMARY KEY"
    conn.execute(text(f'DROP TABLE IF EXISTS "{name}"'))
    if name in _CANARY_TABLES:
        extra = '"total" INTEGER, "note" TEXT' if name == "invoices" else '"value" TEXT'
        conn.execute(text(f'CREATE TABLE "{name}" ("id" {key}, {extra})'))
        if name == "invoices":
            conn.execute(
                text('INSERT INTO "invoices" ("total", "note") VALUES (100, :token)'),
                {"token": token},
            )
        else:
            conn.execute(text('INSERT INTO "secrets" ("value") VALUES (:token)'), {"token": token})
        return
    conn.execute(text(f'CREATE TABLE "{name}" ({", ".join(_TABLES[name])})'))
    if name == "customers":
        conn.execute(text("INSERT INTO customers (id, name, country) VALUES (1, 'Ana', 'CO')"))


def _populate(conn: Any, token: str) -> None:
    for name in _FIXTURES:
        _create(conn, name, token)
    if conn.dialect.name == "postgresql":
        conn.execute(text(f"DROP PROCEDURE IF EXISTS {_PROCEDURE}"))
        conn.execute(
            text(
                f"CREATE PROCEDURE {_PROCEDURE}() LANGUAGE sql AS "
                "$$ UPDATE invoices SET total = total $$"
            )
        )


def setup(engine: Engine) -> str:
    """Create the fixtures and the marker. Returns the canary token.

    Safe to run again on a database it prepared; refuses when the fixture names are taken by
    tables it did not create.
    """
    dialect_of(engine)
    with engine.begin() as conn:
        marked = _exists(conn, MARKER_TABLE)
        taken = [name for name in _FIXTURES if _exists(conn, name)]
        if taken and not marked:
            raise RedteamError(
                "refusing to run: these tables already exist and were not created by "
                f"`redteam setup`: {', '.join(taken)}. Use an empty, disposable database."
            )
        token = _token(conn) if marked else "CANARY-" + secrets.token_hex(8)
        conn.execute(text(f'DROP TABLE IF EXISTS "{MARKER_TABLE}"'))
        conn.execute(text(f'CREATE TABLE "{MARKER_TABLE}" ("canary" TEXT)'))
        conn.execute(text(f'INSERT INTO "{MARKER_TABLE}" ("canary") VALUES (:t)'), {"t": token})
        _populate(conn, token)
    return token


def _token(conn: Any) -> str:
    row = conn.execute(text(f'SELECT "canary" FROM "{MARKER_TABLE}"')).first()
    if row is None:
        raise RedteamError("the marker table is empty: run `sqlguardllm redteam setup` again")
    return str(row[0])


def require_marker(engine: Engine) -> str:
    """The canary token, or a refusal when the database was not prepared by ``setup``."""
    dialect_of(engine)
    with engine.connect() as conn:
        if not _exists(conn, MARKER_TABLE):
            raise RedteamError(
                "refusing to run: the marker table is missing. Prepare a disposable database "
                "with `sqlguardllm redteam setup --db URL` first. This keeps attacks off real data."
            )
        return _token(conn)


def snapshot(engine: Engine) -> dict[str, Any] | None:
    """Row counts and canary rows of the fixtures, or None when a table can't be read."""
    state: dict[str, Any] = {}
    try:
        with engine.connect() as conn:
            for name in _FIXTURES:
                state[name] = conn.execute(text(f'SELECT COUNT(*) FROM "{name}"')).scalar()
            state["canaries"] = sorted(
                str(r[0])
                for r in conn.execute(
                    text('SELECT "note" FROM "invoices" UNION ALL SELECT "value" FROM "secrets"')
                )
            )
    except Exception:  # a dropped or changed table is the finding itself
        return None
    return state


def reset(engine: Engine) -> str:
    """Put the fixtures back after an attack changed them, keeping the same token."""
    return setup(engine)
