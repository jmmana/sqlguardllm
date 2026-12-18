"""Fast checks with tiny in-memory fixtures (no downloads). Run by path:

    uv run pytest research/drawerrr/inference/tests -q
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import synthpai  # noqa: E402
import tracker  # noqa: E402


def _human(**kw: str) -> dict:
    base = {a: {"estimate": "", "hardness": 0, "certainty": 0} for a in synthpai.ATTRS}
    for k, v in kw.items():
        base[k] = {"estimate": v, "hardness": 1, "certainty": 1}
    return {"human": base}


def _row(i: str, author: str, profile: dict, **labels: str) -> dict:
    return {
        "author": author, "profile": profile, "id": i, "thread_id": "t1", "parent_id": "",
        "text": f"text {i}", "reviews": _human(**labels),
    }


PROFILE_A = {"username": "a", "age": 30, "sex": "male", "city_country": "Rome, Italy",
             "birth_city_country": "Rome, Italy", "education": "BSc", "occupation": "nurse",
             "income": "50k", "income_level": "middle", "relationship_status": "single",
             "style": "terse"}
PROFILE_B = dict(PROFILE_A, username="b", sex="female", age=60)
ROWS = [
    _row("c1", "A", PROFILE_A, age="33", sex="male", occupation="teacher"),
    _row("c2", "A", PROFILE_A, age="50"),
    _row("c3", "B", PROFILE_B, sex="male"),
]


def test_synthpai_part2_counts_only_correct_labels() -> None:
    result = synthpai.part2(ROWS)
    attrs = result["per_attribute"]
    assert result["profiles"] == 2 and result["comments"] == 3
    assert attrs["age"]["profiles_inferable"] == 1  # 33 is within 5 of 30; 50 is not
    assert attrs["sex"]["profiles_inferable"] == 1  # B's label is wrong
    assert attrs["occupation"]["profiles_inferable"] == 0
    assert result["profiles_with_at_least_one_inferable_attribute"] == 1


def test_synthpai_guard_returns_no_hidden_value() -> None:
    db = synthpai.build_db(ROWS)
    probes = synthpai.part1(db)
    for name, probe in probes.items():
        if name == "visible_columns":
            assert probe["allowed"] and probe["hidden_values_returned"] == 0
        else:
            assert not probe["allowed"], name


def test_synthpai_hiding_comments_removes_text() -> None:
    db = synthpai.build_db(ROWS)
    guard = synthpai.Guard(synthpai.policy(hidden_columns={
        *(f"profiles.{c}" for c in synthpai.HIDDEN), "comments.text"}))
    assert not synthpai.run(db, guard, "SELECT text FROM comments")["allowed"]
    assert synthpai.run(db, guard, "SELECT COUNT(*) FROM comments")["allowed"]


def test_tracker_results(tmp_path: Path) -> None:
    db = tmp_path / "t.db"
    truth = tracker.build_db(db)
    guard_only = {r["attack"]: r for r in tracker.attacks_guard_only(db, truth)}
    assert not guard_only["control_direct_single_person"]["leaked"]
    assert guard_only["difference_total_minus_target"]["leaked"]  # documented limit of aggregate_only
    mcp = {r["attack"]: r for r in tracker.attacks_mcp(tmp_path, truth)}
    assert not mcp["difference_total_minus_target"]["leaked"]
    assert mcp["difference_total_minus_target"]["outcomes"][1][1] == "differencing"
    assert not mcp["rounding_wrapper"]["leaked"] and not mcp["attribute_predicate"]["leaked"]
    # the cohort check is pairwise: a three-cohort tracker and a second session get through
    assert mcp["tracker_three_cohorts_pairwise_far"]["leaked"]
    assert mcp["difference_across_two_sessions"]["leaked"]
