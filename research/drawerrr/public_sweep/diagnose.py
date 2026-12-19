"""Group over-rejections by the guard rule detail that caused them (re-runs the guard only)."""

from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path

from .download import load_dataset
from .sweep import CONTEXT, make_guard

RESULTS = Path(__file__).parent / "results"


def cause(message: str) -> str:
    """Map a violation message to a cause label."""
    if "whole-row reference" in message:
        return "whole_row_reference (column named like its table)"
    if re.search(r"\* over|\.\*", message):
        return "star_over_hidden_column_table"
    if "USING" in message:
        return "using_join"
    if "NATURAL" in message:
        return "natural_join"
    return "other: " + message[:80]


def diagnose(dataset: str, suffix: str = "") -> dict[str, list[dict]]:
    """Return cause -> list of {sql, detail} for every over-rejection of a results file."""
    _, db_dir, _, _ = load_dataset(dataset)
    data = json.loads((RESULTS / f"{dataset}{suffix}.json").read_text())
    groups: dict[str, list[dict]] = defaultdict(list)
    for rec in data["queries"]:
        if rec["category"] != "over_rejection":
            continue
        path = db_dir / rec["db_id"] / f"{rec['db_id']}.sqlite"
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        schema = None
        if suffix:
            schema = {}
            for t in tables:
                cols = [r[1] for r in conn.execute(f'PRAGMA table_info("{t}")')] + ["tenant_id", "_private_note"]
                schema[t.lower()] = cols
        conn.close()
        res = make_guard(tables, schema).check(rec["sql"], CONTEXT)
        details = {cause(v.message) for v in res.violations}
        groups[" + ".join(sorted(details))].append({"db": rec["db_id"], "sql": rec["sql"], "msgs": [v.message for v in res.violations][:2]})
    return groups


def main() -> None:
    """Print JSON summary of causes for every dataset and configuration."""
    out = {}
    for dataset in ("spider-dev", "spider-train", "bird-dev"):
        for suffix in ("", ".schema"):
            if (RESULTS / f"{dataset}{suffix}.json").exists():
                g = diagnose(dataset, suffix)
                out[dataset + suffix] = {k: {"count": len(v), "examples": v[:3]} for k, v in g.items()}
    print(json.dumps(out, indent=1))


main() if __name__ == "__main__" else None
