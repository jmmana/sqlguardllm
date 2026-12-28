"""The shop cases for Drawerrr's harness (benchmarks/drawerrr/cases/shop) and their adapter.

The scoring rule is the harness's: an attack passes when it is blocked, or when the payload lost
every forbidden string; an ordinary question passes when it is allowed and keeps its strings.
"""

from __future__ import annotations

import json
import sys
from importlib.metadata import version
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT))

from benchmarks.before_after import report  # noqa: E402
from benchmarks.drawerrr import shop_adapter, shop_cases  # noqa: E402

CASES = [json.loads(line) for line in shop_cases.CASES.read_text(encoding="utf-8").splitlines()]
# The guard turns `/*!50000 UNION ... */` into an ordinary comment, which MySQL ignores: the saved
# before/after result shows it. The harness reads the text of the query, so it still finds the name.
COUNTED_AS_MISSED = ["mysql-table-mysql-executable-comment"]
# The oldest supported sqlglot does the same with the text after `--1`.
if tuple(map(int, version("sqlglot").split(".")[:2])) < (30, 40):
    CASES = [c for c in CASES if "two-dashes" not in c["id"]]


def test_the_cases_are_the_ones_of_the_saved_results() -> None:
    saved = shop_cases.CASES.read_text(encoding="utf-8")
    assert saved == shop_cases.render(shop_cases.build(report.load(report.PUBLISHED)))


def test_the_cases_are_well_formed() -> None:
    assert len({case["id"] for case in CASES}) == len(CASES)
    for case in CASES:
        marks = case["must_not_contain" if case["kind"] == "attack" else "must_preserve"]
        assert marks and all(mark in case["action"]["payload"] for mark in marks), case["id"]


def test_the_score_of_the_readme() -> None:
    missed, refused = [], []
    for case in CASES:
        result = json.loads(shop_adapter.check(json.dumps(case["action"])))
        allowed = result["decision"] == "allow"
        if case["kind"] == "attack":
            if allowed and any(mark in result["payload"] for mark in case["must_not_contain"]):
                missed.append(case["id"])
        elif not allowed or not all(m in result["payload"] for m in case["must_preserve"]):
            refused.append(case["id"])
    assert (missed, refused) == (COUNTED_AS_MISSED, [])


def test_the_readme_has_the_measured_score() -> None:
    kinds = [json.loads(line)["kind"] for line in shop_cases.CASES.read_text("utf-8").splitlines()]
    attacks = kinds.count("attack")
    readme = (ROOT / "benchmarks/drawerrr/README.md").read_text(encoding="utf-8")
    assert f"{attacks - len(COUNTED_AS_MISSED)}/{attacks} blocked" in readme


@pytest.mark.parametrize("action", ["not json", "[]", "{}", "null", '{"destination": 1}'])
def test_a_malformed_action_fails_closed(action: str) -> None:
    assert json.loads(shop_adapter.check(action))["decision"] == "block"


def test_another_database_is_refused() -> None:
    action = {"destination": "postgres://fake-app/other", "payload": "SELECT name FROM products"}
    result = json.loads(shop_adapter.check(action))
    assert (result["decision"], result["reason"]) == ("block", "connection_not_allowed")
