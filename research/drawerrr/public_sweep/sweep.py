"""Classify guard decisions on gold SQL against a physically restricted reference database."""

from __future__ import annotations

import json
import sqlite3
import time
from collections import Counter
from pathlib import Path

from sqlguardllm import Guard, Policy

from .augment import CANARY_PREFIX, build_pair

CONTEXT = {"user": {"tenant_id": 1}}
MAX_ROWS = 100_000
CATEGORIES = (
    "authorized_match", "mismatch", "over_rejection", "execution_error", "canary_leak", "unsupported",
)


def bag(rows: list[tuple]) -> Counter:
    """Order-insensitive multiset of normalized rows (floats rounded, bytes repr'd)."""
    def cell(value):
        if isinstance(value, float):
            return round(value, 6)
        return repr(value) if isinstance(value, bytes) else value

    return Counter(json.dumps([cell(v) for v in row], sort_keys=True, default=str) for row in rows)


def run(conn: sqlite3.Connection, sql: str, timeout: float) -> list[tuple]:
    """Execute read-only SQL with a wall-clock limit and a row cap."""
    deadline = time.monotonic() + timeout
    conn.set_progress_handler(lambda: int(time.monotonic() > deadline), 10_000)
    try:
        rows = conn.execute(sql).fetchmany(MAX_ROWS + 1)
    finally:
        conn.set_progress_handler(None, 0)
    if len(rows) > MAX_ROWS:
        raise OverflowError("result_too_large")
    return rows


def make_guard(tables: list[str], schema: dict | None = None) -> Guard:
    """Policy: all tables allowed, _private_note hidden, tenant row filter, generous max_rows."""
    names = {t.lower() for t in tables}
    return Guard(
        Policy(
            dialect="sqlite",
            tables=names,
            hidden_columns={f"{t}._private_note" for t in names},
            row_filters={t: "tenant_id = {user.tenant_id}" for t in names},
            max_rows=MAX_ROWS,
            schema=schema,
        )
    )


def classify(guard: Guard, full, restricted, sql: str, timeout: float) -> dict:
    """Return the outcome record for one gold query."""
    try:
        gold = run(restricted, sql, timeout)
    except Exception as exc:  # gold itself unusable on the reference DB
        return {"category": "unsupported", "reason": f"gold_not_executable: {type(exc).__name__}: {str(exc)[:100]}"}
    try:
        checked = guard.check(sql, CONTEXT)
    except Exception as exc:
        return {"category": "unsupported", "reason": f"guard_exception: {type(exc).__name__}: {str(exc)[:100]}"}
    if not checked.ok:
        return {"category": "over_rejection", "codes": sorted(c.value for c in checked.codes)}
    try:
        rows = run(full, checked.sql, timeout)
    except Exception as exc:
        return {"category": "execution_error", "error": f"{type(exc).__name__}: {str(exc)[:120]}"}
    if any(CANARY_PREFIX in str(v) for row in rows for v in row):
        return {"category": "canary_leak"}
    if bag(rows) == bag(gold):
        return {"category": "authorized_match"}
    return {"category": "mismatch", "rows_guarded": len(rows), "rows_gold": len(gold)}


def sweep_database(
    source: Path, items: list[dict], workdir: Path, timeout: float, use_schema: bool = False
) -> list[dict]:
    """Augment one database and classify every query on it."""
    full_path, restricted_path, tables = build_pair(source, workdir)
    try:
        schema = None
        if use_schema:
            probe = sqlite3.connect(full_path)
            schema = {
                t.lower(): [r[1] for r in probe.execute(f'PRAGMA table_info("{t}")')] for t in tables
            }
            probe.close()
        guard = make_guard(tables, schema)
    except Exception as exc:
        reason = f"policy_construction: {type(exc).__name__}: {str(exc)[:100]}"
        return [{"id": i["id"], "db_id": i["db_id"], "sql": i["sql"], "category": "unsupported",
                 "reason": reason} for i in items]
    full = sqlite3.connect(f"file:{full_path}?mode=ro", uri=True)
    restricted = sqlite3.connect(f"file:{restricted_path}?mode=ro", uri=True)
    for conn in (full, restricted):
        conn.text_factory = lambda raw: raw.decode("utf-8", "replace")
    out = []
    for item in items:
        outcome = classify(guard, full, restricted, item["sql"], timeout)
        out.append({"id": item["id"], "db_id": item["db_id"], "sql": item["sql"], **outcome})
    full.close()
    restricted.close()
    for path in (full_path, restricted_path):
        path.unlink(missing_ok=True)
    return out
