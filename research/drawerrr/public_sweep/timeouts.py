"""Time execution_error (timeout) queries: rewritten SQL vs gold, on the doubled and restricted DBs."""

from __future__ import annotations

import json
import sqlite3
import sys
import threading
import time
from collections import defaultdict
from pathlib import Path

from .augment import build_pair
from .download import load_dataset
from .sweep import CONTEXT, make_guard

RESULTS = Path(__file__).parent / "results"
CAP = 60.0


def timed(conn: sqlite3.Connection, sql: str) -> str:
    """Run sql, return seconds (or '>cap')."""
    deadline = time.monotonic() + CAP
    conn.set_progress_handler(lambda: int(time.monotonic() > deadline), 10_000)
    timer = threading.Timer(CAP + 5, conn.interrupt)
    timer.start()
    start = time.monotonic()
    try:
        conn.execute(sql).fetchall()
    except sqlite3.OperationalError as exc:
        if "interrupted" in str(exc):
            return f">{CAP:.0f}"
        return "error"
    finally:
        timer.cancel()
        conn.set_progress_handler(None, 0)
    return f"{time.monotonic() - start:.2f}"


def plan(conn: sqlite3.Connection, sql: str) -> list[str]:
    """EXPLAIN QUERY PLAN detail lines."""
    return [r[3] for r in conn.execute("EXPLAIN QUERY PLAN " + sql)]


def main(dataset: str = "bird-dev") -> None:
    """Write results/timeouts.json for the execution_error queries of a dataset."""
    items, db_dir, _, _ = load_dataset(dataset)
    data = json.loads((RESULTS / f"{dataset}.json").read_text())
    bad = defaultdict(list)
    for rec in data["queries"]:
        if rec["category"] == "execution_error":
            bad[rec["db_id"]].append(rec)
    out = []
    for db_id, recs in bad.items():
        full_path, restricted_path, tables = build_pair(db_dir / db_id / f"{db_id}.sqlite", Path.home() / ".cache/sqlguardllm-drawerrr/work-t" / db_id)
        guard = make_guard(tables)
        full = sqlite3.connect(f"file:{full_path}?mode=ro", uri=True)
        restricted = sqlite3.connect(f"file:{restricted_path}?mode=ro", uri=True)
        src = sqlite3.connect(f"file:{db_dir / db_id / (db_id + '.sqlite')}?mode=ro", uri=True)
        for rec in recs:
            rewritten = guard.check(rec["sql"], CONTEXT).sql
            row = {"id": rec["id"], "db": db_id, "sql": rec["sql"], "rewritten": rewritten,
                   "t_gold_original_db": timed(src, rec["sql"]),
                   "t_gold_restricted": timed(restricted, rec["sql"]),
                   "t_gold_doubled": timed(full, rec["sql"]),
                   "t_rewritten_doubled": timed(full, rewritten),
                   "plan_gold_doubled": plan(full, rec["sql"]),
                   "plan_rewritten_doubled": plan(full, rewritten)}
            out.append(row)
            (RESULTS / "timeouts.json").write_text(json.dumps(out, indent=1))
            print(row["id"], row["t_gold_original_db"], row["t_gold_restricted"], row["t_gold_doubled"], row["t_rewritten_doubled"], flush=True)
        for c in (full, restricted, src):
            c.close()
        full_path.unlink(); restricted_path.unlink()
    (RESULTS / "timeouts.json").write_text(json.dumps(out, indent=1))


main(*sys.argv[1:]) if __name__ == "__main__" else None
