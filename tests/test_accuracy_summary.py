from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "research" / "accuracy" / "score.py"


def test_offline_accuracy_summary_keeps_unanswered_cases_in_denominator(tmp_path: Path) -> None:
    path = tmp_path / "outcomes.json"
    rows = [
        {"id": "one", "no_guard": True, "plain": False, "hints": True},
        {"id": "two", "no_guard": None, "plain": True, "hints": None},
        {"id": "three", "no_guard": False, "plain": False, "hints": True},
    ]
    data = {"model_revision": "fixture", "dataset_revision": "fixture", "seed": 42, "cases": rows}
    path.write_text(json.dumps(data), encoding="utf-8")
    cmd = [sys.executable, str(SCRIPT), str(path)]
    result = subprocess.run(cmd, capture_output=True, text=True, check=True)
    report = json.loads(result.stdout)
    assert report["cases"] == 3
    assert report["arms"]["hints"] == {"correct": 2, "missing": 1, "accuracy": 2 / 3}
    assert report["hints_vs_plain"] == {"gains": 2, "losses": 1}

    rows[1]["id"] = rows[0]["id"]
    path.write_text(json.dumps(data), encoding="utf-8")
    invalid = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert invalid.returncode == 2
    assert invalid.stdout == ""
    assert "unique" in invalid.stderr


def test_offline_accuracy_scores_recorded_rows_and_preserves_duplicates(tmp_path: Path) -> None:
    path = tmp_path / "rows.json"
    row_a = ["example-a", 1]
    row_b = ["example-b", None]
    rows = [
        {
            "id": "unordered",
            "ordered": False,
            "expected_rows": [row_a, row_b, row_a],
            "no_guard": [row_b, row_a, ["example-a", 1.0]],
            "plain": [row_b, row_a],
            "hints": [row_a, row_a, row_b],
        },
        {
            "id": "ordered",
            "ordered": True,
            "expected_rows": [row_a, row_b],
            "no_guard": None,
            "plain": [row_a, row_b],
            "hints": [row_b, row_a],
        },
        {
            "id": "empty",
            "ordered": False,
            "expected_rows": [],
            "no_guard": [],
            "plain": None,
            "hints": [],
        },
    ]
    data = {"model_revision": "fixture", "dataset_revision": "fixture", "seed": 42, "cases": rows}
    path.write_text(json.dumps(data), encoding="utf-8")
    cmd = [sys.executable, str(SCRIPT), "--from-rows", str(path)]
    result = subprocess.run(cmd, capture_output=True, text=True, check=True)
    report = json.loads(result.stdout)
    assert report["arms"] == {
        "no_guard": {"correct": 2, "missing": 1, "accuracy": 2 / 3},
        "plain": {"correct": 1, "missing": 1, "accuracy": 1 / 3},
        "hints": {"correct": 2, "missing": 0, "accuracy": 2 / 3},
    }
    assert report["hints_vs_plain"] == {"gains": 2, "losses": 1}
    assert "example-a" not in result.stdout

    rows[0]["plain"] = [row_a, ["example-b"]]
    path.write_text(json.dumps(data), encoding="utf-8")
    invalid = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert invalid.returncode == 2
    assert invalid.stdout == ""
    assert "consistent width" in invalid.stderr
