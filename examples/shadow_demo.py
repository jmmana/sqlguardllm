"""Shadow mode demo: compare two policies on synthetic traffic, enforcing only the active one.

    uv run python examples/shadow_demo.py

The active policy decides what runs. The candidate (it hides customers.email and caps rows at
100) only records what it WOULD have decided. Nothing printed contains SQL, literals or
identities.
"""

from __future__ import annotations

import contextlib
import json
import sqlite3
from contextlib import closing
from typing import Any

from sqlguardllm import Guard, GuardViolation, Policy
from sqlguardllm.shadow import ShadowGuard

ACTIVE = Policy(dialect="sqlite", tables={"invoices", "customers"}, max_rows=1000)
CANDIDATE = Policy(
    dialect="sqlite",
    tables={"invoices", "customers"},
    hidden_columns={"customers.email"},
    max_rows=100,
)

# Synthetic traffic: no real data.
TRAFFIC = [
    "SELECT id, total FROM invoices WHERE total > 100",
    "SELECT id, total FROM invoices WHERE total > 200",
    "SELECT name FROM customers",
    "SELECT name, email FROM customers",
    "SELECT id FROM payroll",
    "DELETE FROM invoices",
]


def main() -> dict[str, Any]:
    executed: list[str] = []
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE invoices (id INTEGER, total INTEGER)")
        db.execute("CREATE TABLE customers (name TEXT, email TEXT)")

        def run(sql: str) -> list[tuple[Any, ...]]:
            executed.append(sql)
            return db.execute(sql).fetchall()

        shadow = ShadowGuard(Guard(ACTIVE), candidate=CANDIDATE)
        guarded = shadow.wrap(run)
        for sql in TRAFFIC:
            with contextlib.suppress(GuardViolation):  # the active policy refused it
                guarded(sql)
    report = shadow.report().to_dict()
    print(json.dumps(report, indent=2))
    print(f"queries run by the active policy: {len(executed)} of {len(TRAFFIC)}")
    return report


if __name__ == "__main__":
    main()
