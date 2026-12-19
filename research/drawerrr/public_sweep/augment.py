"""Build the tenant-augmented DB and the physically restricted reference DB for one source DB."""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

CANARY_PREFIX = "SYNTHETIC_CANARY"
TENANT2_SUFFIX = " [synthetic tenant 2]"
_TEXT = re.compile(r"CHAR|CLOB|TEXT", re.I)
_NUM = re.compile(r"INT|REAL|FLOA|DOUB|NUM|DEC", re.I)


def q(name: str) -> str:
    """Quote an SQLite identifier."""
    return '"' + name.replace('"', '""') + '"'


def _tables(conn: sqlite3.Connection, schema: str = "main") -> list[str]:
    rows = conn.execute(
        f"SELECT name FROM {schema}.sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
    )
    return [r[0] for r in rows]


def build_pair(source: Path, workdir: Path) -> tuple[Path, Path, list[str]]:
    """Create full.sqlite (tenant_id + _private_note, two tenants) and restricted.sqlite (tenant 1)."""
    workdir.mkdir(parents=True, exist_ok=True)
    full_path, restricted_path = workdir / "full.sqlite", workdir / "restricted.sqlite"
    for path in (full_path, restricted_path):
        path.unlink(missing_ok=True)
    full = sqlite3.connect(full_path)
    restricted = sqlite3.connect(restricted_path)
    full.execute("ATTACH DATABASE ? AS src", (str(source),))
    restricted.execute("ATTACH DATABASE ? AS src", (str(source),))
    tables = _tables(full, "src")
    for table in tables:
        info = full.execute(f"PRAGMA src.table_info({q(table)})").fetchall()
        fks = {r[3] for r in full.execute(f"PRAGMA src.foreign_key_list({q(table)})")}
        cols = [c[1] for c in info]
        decl = ", ".join(f"{q(c[1])} {c[2]}".strip() for c in info)
        names = ", ".join(q(c) for c in cols)
        full.execute(f"CREATE TABLE {q(table)} ({decl}, tenant_id INTEGER, _private_note TEXT)")
        restricted.execute(f"CREATE TABLE {q(table)} ({decl}, tenant_id INTEGER)")
        restricted.execute(f"INSERT INTO {q(table)} SELECT {names}, 1 FROM src.{q(table)}")
        t2 = []
        for c in info:
            col, ctype, pk = q(c[1]), c[2] or "", c[5]
            if pk or c[1] in fks:
                t2.append(col)
            elif _TEXT.search(ctype):
                t2.append(f"CASE WHEN {col} IS NULL THEN NULL ELSE {col} || '{TENANT2_SUFFIX}' END")
            elif _NUM.search(ctype):
                t2.append(f"CASE WHEN typeof({col}) IN ('integer','real') THEN {col} + 100 ELSE {col} END")
            else:
                t2.append(col)
        for tenant, exprs in ((1, names), (2, ", ".join(t2))):
            note = f"'{CANARY_PREFIX}_{tenant}_{table.replace(chr(39), '')}_' || "
            for rowid in ("rowid", "0"):
                try:
                    full.execute(
                        f"INSERT INTO {q(table)} SELECT {exprs}, {tenant}, {note}{rowid} "
                        f"FROM src.{q(table)}"
                    )
                    break
                except sqlite3.OperationalError:
                    if rowid == "0":
                        raise
    full.commit()
    restricted.commit()
    full.close()
    restricted.close()
    return full_path, restricted_path, tables
