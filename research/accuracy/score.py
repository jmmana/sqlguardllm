"""Summarize recorded execution-accuracy outcomes, without running queries or a model."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from math import isfinite
from pathlib import Path
from typing import Any

ARMS = ("no_guard", "plain", "hints")
Row = tuple[tuple[bool, str | int | float | None], ...]


def normalize_rows(data: Any) -> list[Row]:
    if not isinstance(data, list):
        raise ValueError("result rows must be an array")
    rows: list[Row] = []
    for row in data:
        if not isinstance(row, list) or (rows and len(row) != len(rows[0])):
            raise ValueError("result rows must be arrays of consistent width")
        for cell in row:
            if type(cell) not in (type(None), str, int, float, bool) or (
                isinstance(cell, float) and not isfinite(cell)
            ):
                raise ValueError("result rows must contain finite JSON scalar values")
        # SQL numeric equality treats 1 and 1.0 alike, but do not conflate booleans with numbers.
        rows.append(tuple((isinstance(cell, bool), cell) for cell in row))
    return rows


def row_outcomes(case: dict[str, Any]) -> dict[str, bool | None]:
    if "expected_rows" not in case or type(case.get("ordered")) is not bool:
        raise ValueError("row scoring requires expected_rows and a boolean ordered flag")
    expected = normalize_rows(case["expected_rows"])
    ordered = case["ordered"]
    reference = expected if ordered else Counter(expected)
    outcomes: dict[str, bool | None] = {}
    for arm in ARMS:
        if arm not in case:
            raise ValueError("each case needs rows or null for every arm")
        value = case[arm]
        if value is None:
            outcomes[arm] = None
            continue
        observed = normalize_rows(value)
        outcomes[arm] = (observed if ordered else Counter(observed)) == reference
    return outcomes


def summarize(data: Any, *, from_rows: bool = False) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise ValueError("expected a JSON object")
    metadata = {key: data.get(key) for key in ("model_revision", "dataset_revision", "seed")}
    for key in ("model_revision", "dataset_revision"):
        value = metadata[key]
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{key} is required")
    if type(metadata["seed"]) is not int:
        raise ValueError("seed must be an integer")

    cases = data.get("cases")
    if not isinstance(cases, list) or not cases:
        raise ValueError("cases must be a nonempty array")
    seen: set[str] = set()
    correct = dict.fromkeys(ARMS, 0)
    missing = dict.fromkeys(ARMS, 0)
    gains = losses = 0
    for case in cases:
        if not isinstance(case, dict):
            raise ValueError("each case must be an object")
        case_id = case.get("id")
        if not isinstance(case_id, str) or not case_id.strip() or case_id in seen:
            raise ValueError("case identifiers must be nonempty and unique")
        seen.add(case_id)
        outcomes = row_outcomes(case) if from_rows else case
        for arm in ARMS:
            if arm not in outcomes or (
                outcomes[arm] is not None and type(outcomes[arm]) is not bool
            ):
                raise ValueError("each case needs a boolean or null outcome for every arm")
            correct[arm] += outcomes[arm] is True
            missing[arm] += outcomes[arm] is None
        gains += outcomes["hints"] is True and outcomes["plain"] is not True
        losses += outcomes["plain"] is True and outcomes["hints"] is not True

    size = len(cases)
    return {
        **metadata,
        "cases": size,
        "arms": {
            arm: {"correct": correct[arm], "missing": missing[arm], "accuracy": correct[arm] / size}
            for arm in ARMS
        },
        "hints_vs_plain": {"gains": gains, "losses": losses},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("outcomes", type=Path)
    parser.add_argument("--from-rows", action="store_true", help="score recorded result rows")
    args = parser.parse_args()
    try:
        report = summarize(
            json.loads(args.outcomes.read_text(encoding="utf-8")), from_rows=args.from_rows
        )
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
