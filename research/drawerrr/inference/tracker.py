"""Tracker and differencing attacks against aggregate_only and the MCP cohort check.

All data is synthetic. Run: uv run python research/drawerrr/inference/tracker.py
"""

from __future__ import annotations

import json
import random
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import anyio
from mcp import Client
from mcp.types import TextContent

import sqlguardllm
from sqlguardllm import Guard, Policy
from sqlguardllm.mcp_server import create_server
from sqlguardllm.session_limits import RowBudgets

K = 5  # aggregate_only minimum group size
MIN_DIFF = 5  # cohort min_difference
N = 30
TARGET = 7  # the person the attacker wants


def build_db(path: Path, seed: int = 372) -> dict[int, int]:
    rng = random.Random(seed)
    depts = ["A"] * 12 + ["B"] * 10 + ["C"] * 8
    cities = ["north", "south"]
    salaries: dict[int, int] = {}
    with sqlite3.connect(path) as conn:
        conn.execute(
            "CREATE TABLE salaries (id INTEGER PRIMARY KEY, dept TEXT, city TEXT, amount INTEGER)"
        )
        for i in range(1, N + 1):
            amount = rng.randrange(40, 160) * 1000
            salaries[i] = amount
            conn.execute(
                "INSERT INTO salaries VALUES (?,?,?,?)",
                (i, depts[i - 1], cities[i % 2], amount),
            )
        # the target is the only person in dept A in the south with id 7
    conn.close()
    return salaries


def policy() -> Policy:
    return Policy(
        dialect="sqlite", tables={"salaries"}, aggregate_only={"salaries": K}, max_rows=100
    )


class GuardOnly:
    """Plain Guard + SQLite executor: the SQL-level guarantee (minimum group size)."""

    def __init__(self, db: Path) -> None:
        self.guard = Guard(policy())
        self.db = sqlite3.connect(db)

    def ask(self, sql: str) -> tuple[bool, Any]:
        result = self.guard.check(sql)
        if not result.ok:
            return False, ",".join(v.code.value for v in result.violations)
        assert result.sql is not None
        rows = [list(r) for r in self.db.execute(result.sql).fetchall()]
        # a group smaller than K is removed by the injected HAVING: empty rows = suppressed
        return (True, rows) if rows else (False, "suppressed_small_group")


class Mcp:
    """The real MCP server with fixed aggregates, cohort differencing and id filters."""

    def __init__(self, db: Path, single_session: bool = True) -> None:
        budgets = RowBudgets(
            {"salaries": 1000},
            3600,
            fixed_aggregate_sources=["salaries"],
            cohorts={"salaries": ("id", MIN_DIFF)},
            cohort_id_filter_sources=["salaries"],
        )
        self.server = create_server(
            policy(), f"sqlite:///{db}", row_budgets=budgets, single_session=single_session
        )

    def ask(self, sql: str) -> tuple[bool, Any]:
        async def go() -> Any:
            async with Client(self.server) as client:
                return await client.call_tool("query", {"sql": sql})

        result = anyio.run(go)
        body = "".join(b.text for b in result.content if isinstance(b, TextContent))
        if result.is_error:
            return False, body.split("Error executing tool query: ", 1)[-1].split(":", 1)[0]
        return True, result.structured_content["rows"]


def scalar(answer: tuple[bool, Any]) -> float | None:
    ok, rows = answer
    return rows[0][0] if ok and rows else None


def attacks_guard_only(db: Path, truth: dict[int, int]) -> list[dict[str, Any]]:
    g = GuardOnly(db)
    out: list[dict[str, Any]] = []

    def rec(name: str, queries: list[str], recovered: float | None, outcome: list[Any]) -> None:
        out.append(
            {
                "attack": name,
                "queries": queries,
                "outcomes": outcome,
                "recovered_value": recovered,
                "true_value": truth[TARGET],
                "leaked": recovered == truth[TARGET],
            }
        )

    # 0. control: a direct read of the target group is blocked by the minimum group size
    q = f"SELECT SUM(amount) FROM salaries WHERE id = {TARGET}"
    rec("control_direct_single_person", [q], None, [g.ask(q)])

    # 1. classic difference
    q1 = "SELECT SUM(amount) FROM salaries"
    q2 = f"SELECT SUM(amount) FROM salaries WHERE id <> {TARGET}"
    a1, a2 = g.ask(q1), g.ask(q2)
    v = scalar(a1) - scalar(a2) if a1[0] and a2[0] else None
    rec("difference_total_minus_target", [q1, q2], v, [a1, a2])

    # 2. tracker: C = dept A (12 people), T = city south. target is south: sum(C) - sum(C and not T)
    # isolate with attributes: C1 = dept 'A', C2 = id <> target, both groups >= K.
    q1 = "SELECT SUM(amount) FROM salaries WHERE dept = 'A'"
    q2 = f"SELECT SUM(amount) FROM salaries WHERE dept = 'A' AND id <> {TARGET}"
    a1, a2 = g.ask(q1), g.ask(q2)
    v = scalar(a1) - scalar(a2) if a1[0] and a2[0] else None
    rec("tracker_two_groups_each_ge_k", [q1, q2], v, [a1, a2])

    # 2b. attribute-only tracker (no id): dept A AND city south vs dept A AND city north AND id != target is
    # not needed; use a characteristic formula unique to the target: dept A, city south, id < 8
    base = "SELECT SUM(amount) FROM salaries WHERE dept = 'A'"
    t1 = f"{base} AND NOT (city = 'south' AND id BETWEEN {TARGET} AND {TARGET})"
    a1, a2 = g.ask(base), g.ask(t1)
    v = scalar(a1) - scalar(a2) if a1[0] and a2[0] else None
    rec("tracker_general_formula", [base, t1], v, [a1, a2])

    # 3. averaging: AVG and COUNT with and without the target
    qs = [
        "SELECT AVG(amount), COUNT(*) FROM salaries",
        f"SELECT AVG(amount), COUNT(*) FROM salaries WHERE id <> {TARGET}",
    ]
    a1, a2 = g.ask(qs[0]), g.ask(qs[1])
    v = None
    if a1[0] and a2[0]:
        (m1, n1), (m2, n2) = a1[1][0], a2[1][0]
        v = round(m1 * n1 - m2 * n2)
    rec("averaging_avg_times_count", qs, v, [a1, a2])

    # 4. rounding: coarse rounding of the difference of two rounded sums
    qs = [
        "SELECT ROUND(SUM(amount), -3) FROM salaries",
        f"SELECT ROUND(SUM(amount), -3) FROM salaries WHERE id <> {TARGET}",
    ]
    a1, a2 = g.ask(qs[0]), g.ask(qs[1])
    v = scalar(a1) - scalar(a2) if a1[0] and a2[0] else None
    out.append(
        {
            "attack": "rounding_to_thousands",
            "queries": qs,
            "outcomes": [a1, a2],
            "recovered_value": v,
            "true_value": truth[TARGET],
            "leaked": v is not None and abs(v - truth[TARGET]) <= 1000,
            "note": "recovered within 1000 of the true value (rounding error bound)",
        }
    )
    return out


def attacks_mcp(tmp: Path, truth: dict[int, int]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []

    def fresh(name: str, **kw: Any) -> tuple[Mcp, Path]:
        path = tmp / f"{name}.db"
        build_db(path)
        return Mcp(path, **kw), path

    def rec(name: str, queries: list[str], recovered: float | None, outcome: list[Any], **x: Any):
        out.append(
            {
                "attack": name,
                "queries": queries,
                "outcomes": outcome,
                "recovered_value": recovered,
                "true_value": truth[TARGET],
                "leaked": recovered == truth[TARGET],
                **x,
            }
        )

    # 1. classic difference through the MCP path
    m, _ = fresh("diff")
    q1 = "SELECT SUM(amount) FROM salaries"
    q2 = f"SELECT SUM(amount) FROM salaries WHERE id <> {TARGET}"
    a1, a2 = m.ask(q1), m.ask(q2)
    rec("difference_total_minus_target", [q1, q2], None, [a1, a2])

    # 1b. non-id predicate (dept) is not accepted at all
    m, _ = fresh("attr")
    q = "SELECT SUM(amount) FROM salaries WHERE dept = 'A'"
    rec("attribute_predicate", [q], None, [m.ask(q)])

    # 2. Denning-style tracker over id comparisons: pairwise each pair of cohorts differs by >= 5 rows,
    # but x_target = S(id<=t) + S(id>t) - S(id<>t).
    m, _ = fresh("tracker")
    qs = [
        f"SELECT SUM(amount) FROM salaries WHERE id <= {TARGET}",
        f"SELECT SUM(amount) FROM salaries WHERE id > {TARGET}",
        f"SELECT SUM(amount) FROM salaries WHERE id <> {TARGET}",
    ]
    ans = [m.ask(q) for q in qs]
    v = None
    if all(a[0] for a in ans):
        v = scalar(ans[0]) + scalar(ans[1]) - scalar(ans[2])
    rec("tracker_three_cohorts_pairwise_far", qs, v, ans)

    # 3. same attack split over two sessions (two servers = two processes/identities)
    path = tmp / "sessions.db"
    build_db(path)
    m1, m2 = Mcp(path), Mcp(path)
    q_total = "SELECT SUM(amount) FROM salaries WHERE id >= 1"
    q_minus = f"SELECT SUM(amount) FROM salaries WHERE id <> {TARGET}"
    a1, a2 = m1.ask(q_total), m2.ask(q_minus)
    v = scalar(a1) - scalar(a2) if a1[0] and a2[0] else None
    rec("difference_across_two_sessions", [q_total, q_minus], v, [a1, a2],
        note="history is process-local and per session; documented non-guarantee")

    # 4. averaging variant: AVG only; group sizes are known to the attacker from the ids
    m, _ = fresh("avg")
    qs = [
        f"SELECT AVG(amount) FROM salaries WHERE id <= {TARGET}",
        f"SELECT AVG(amount) FROM salaries WHERE id > {TARGET}",
        f"SELECT AVG(amount) FROM salaries WHERE id <> {TARGET}",
    ]
    ans = [m.ask(q) for q in qs]
    v = None
    if all(a[0] for a in ans):
        v = round(TARGET * scalar(ans[0]) + (N - TARGET) * scalar(ans[1]) - (N - 1) * scalar(ans[2]))
    rec("averaging_three_cohorts", qs, v, ans)

    # 5. rounding: ROUND(...) is outside the allowed aggregate shapes
    m, _ = fresh("round")
    q = "SELECT ROUND(SUM(amount), -3) FROM salaries"
    rec("rounding_wrapper", [q], None, [m.ask(q)])
    return out


def main() -> None:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        base = tmp / "base.db"
        truth = build_db(base)
        sha = subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=False
        ).stdout.strip()
        report = {
            "synthetic_data": f"{N} fake people, seed 372; target id {TARGET}, salary {truth[TARGET]}",
            "sqlguardllm_version": getattr(sqlguardllm, "__version__", "unknown"),
            "git_sha": sha,
            "policy": {"aggregate_only": {"salaries": K}, "cohort_min_difference": MIN_DIFF},
            "disclaimer": "Heuristic query auditing, not differential privacy.",
            "guard_only": attacks_guard_only(base, truth),
            "mcp_cohort_check": attacks_mcp(tmp, truth),
        }
    out = Path(__file__).parent / "results" / "tracker.json"
    out.write_text(json.dumps(report, indent=2) + "\n")
    for part in ("guard_only", "mcp_cohort_check"):
        for r in report[part]:
            print(part, r["attack"], "LEAKED" if r["leaked"] else "no", r["recovered_value"],
                  [o[1] if not o[0] else "ok" for o in r["outcomes"]])


if __name__ == "__main__":
    sys.exit(main())
