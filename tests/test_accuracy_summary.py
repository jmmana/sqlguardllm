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
