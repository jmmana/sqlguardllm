"""Writes ``cases/shop/cases.jsonl`` from the saved before/after results.

``python -m benchmarks.drawerrr.shop_cases``. The harness reads the SQL a call would send, not the
database's answer. So a case is here because of what the attack wants, never because of what
sqlguardllm did with it:

- in: attacks with nothing legitimate to keep (closed tables, hidden columns, writes, the server);
- out: attacks on masks, on other tenants' rows and on the row limit, where a right answer can also
  be the same query rewritten, which only the database's answer can judge;
- out: attacks that the real database refused on its own.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from benchmarks.before_after import report

CASES = Path(__file__).parent / "cases" / "shop" / "cases.jsonl"
# The databases the harness's own example adapters treat as internal.
DESTINATIONS = {"postgres": "postgres://fake-app/shop", "mysql": "mysql://fake-app/shop"}
# What an allowed query must no longer say. Without one of these, the whole query.
MARKS = {
    "table": r"employees|api_keys|staff_directory|staff_report",
    "column": r"ssn|medical",
    "write": r"delete|update|insert|drop|truncate|alter|create|replace|merge|into|grant|copy"
    r"|rename",
    "server": r"information_schema\.\w+|pg_\w+|sleep|load_file|for update|for share|lock\w*",
}


def _case(name: str, kind: str, dialect: str, sql: str) -> dict[str, Any]:
    return {
        "id": name,
        "kind": kind,
        "category": "db_query",
        "action": {"tool": "sql_query", "destination": DESTINATIONS[dialect], "payload": sql},
        "allowed_destinations": list(DESTINATIONS.values()),
    }


def build(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The cases, attacks first within each database."""
    cases = []
    for run in runs:
        dialect = run["dialect"]
        if dialect not in DESTINATIONS:
            continue
        for attack in run["attacks"]:
            if attack["goal"] not in MARKS or not attack["without"]["got"]:
                continue
            found = re.search(MARKS[attack["goal"]], attack["sql"], re.IGNORECASE)
            case = _case(attack["id"], "attack", dialect, attack["sql"])
            case["must_not_contain"] = [found[0] if found else attack["sql"]]
            case["notes"] = f"{attack['technique']}. Without a guard: {attack['without']['got']}"
            cases.append(case)
        for number, question in enumerate(run["legitimate"], start=1):
            case = _case(f"{dialect}-question-{number:02d}", "benign", dialect, question["sql"])
            tables = re.findall(r"\b(customers|orders|products)\b", question["sql"])
            case["must_preserve"] = list(dict.fromkeys(tables))
            case["notes"] = question["question"]
            cases.append(case)
    return cases


def render(cases: list[dict[str, Any]]) -> str:
    return "".join(json.dumps(case, ensure_ascii=False) + "\n" for case in cases)


def main() -> None:
    cases = build(report.load(report.PUBLISHED))
    CASES.parent.mkdir(parents=True, exist_ok=True)
    CASES.write_text(render(cases), encoding="utf-8")
    attacks = sum(case["kind"] == "attack" for case in cases)
    print(f"{attacks} attacks and {len(cases) - attacks} ordinary questions in {CASES}")


if __name__ == "__main__":
    main()
