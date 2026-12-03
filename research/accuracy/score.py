"""Summarize recorded execution-accuracy outcomes, without running queries or a model."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

ARMS = ("no_guard", "plain", "hints")


def summarize(data: Any) -> dict[str, Any]:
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
        for arm in ARMS:
            if arm not in case or (case[arm] is not None and type(case[arm]) is not bool):
                raise ValueError("each case needs a boolean or null outcome for every arm")
            correct[arm] += case[arm] is True
            missing[arm] += case[arm] is None
        gains += case["hints"] is True and case["plain"] is not True
        losses += case["plain"] is True and case["hints"] is not True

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
    args = parser.parse_args()
    try:
        report = summarize(json.loads(args.outcomes.read_text(encoding="utf-8")))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
