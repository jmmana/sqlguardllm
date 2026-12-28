"""``python -m benchmarks.before_after --engine sqlite``: see README.md in this folder."""

from __future__ import annotations

import argparse
import json
import logging
from collections import Counter
from pathlib import Path

from benchmarks.before_after.runner import run_engine

RESULTS = Path(__file__).parents[2] / "playground" / "results" / "data"


def main() -> int:
    parser = argparse.ArgumentParser(prog="benchmarks.before_after", description=__doc__)
    parser.add_argument(
        "--engine", choices=("sqlite", "postgres", "mysql", "sqlserver"), default="sqlite"
    )
    parser.add_argument("--out", type=Path, default=RESULTS, help="folder for <engine>.json")
    args = parser.parse_args()
    logging.getLogger("sqlglot").setLevel(logging.ERROR)  # its notes on statements it won't parse
    result = run_engine(args.engine)
    args.out.mkdir(parents=True, exist_ok=True)
    path = args.out / f"{args.engine}.json"
    path.write_text(json.dumps(result, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    outcomes = Counter(a["outcome"] for a in result["attacks"])
    same = sum(q["same_answer"] for q in result["legitimate"])
    print(
        f"{result['engine']} {result['engine_version']}: {len(result['attacks'])} attacks, "
        f"{dict(outcomes)}; {same}/{len(result['legitimate'])} ordinary questions unchanged; "
        f"state unchanged: {result['guarded_state_unchanged']}; log: {result['server_log']}"
    )
    for attack in result["attacks"]:
        if attack["outcome"] == "leaked":
            print("LEAKED", attack["id"], "|", attack["sql"], "|", attack["with"]["got"])
    for question in result["legitimate"]:
        if not question["same_answer"]:
            print("CHANGED", question["question"], "|", question["sent"], question["reasons"])
    return int(bool(outcomes["leaked"]) or same != len(result["legitimate"]))


if __name__ == "__main__":
    raise SystemExit(main())
