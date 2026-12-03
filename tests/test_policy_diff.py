"""``sqlguardllm diff`` (#293): hardening and relaxation are detected and gate CI."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from sqlguardllm.cli import main
from sqlguardllm.policy_diff import GATES, DiffError, load_cases, run_diff, to_dict

BASE: dict[str, Any] = {
    "dialect": "postgres",
    "tables": ["invoices", "customers", "salaries"],
    "hidden_columns": ["customers.rfc"],
    "masked_columns": {"customers.email": "partial"},
    "row_filters": {"invoices": "branch_id IN ({user.branches})"},
    "required_filters": {"salaries": ["year"]},
    "aggregate_only": {"salaries": 5},
    "max_rows": 100,
}
CTX = {"user": {"branches": [1, 2]}}
CASES = [
    {"name": "invoices", "sql": "SELECT SUM(total) FROM invoices", "context": CTX},
    {"name": "contact", "sql": "SELECT name, email FROM customers"},
    {"name": "tax id", "sql": "SELECT rfc FROM customers"},
    {
        "name": "salary",
        "sql": "SELECT dept, AVG(amount) FROM salaries WHERE year = 2026 GROUP BY dept",
    },
    {"name": "sleep", "sql": "SELECT pg_sleep(1)"},
]


def write(tmp: Path, name: str, data: Any) -> Path:
    path = tmp / name
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def candidate(**changes: Any) -> dict[str, Any]:
    data = {**BASE, **changes}
    return {k: v for k, v in data.items() if v is not None}


def run(tmp: Path, cand: dict[str, Any], *, cases: Any = CASES) -> Any:
    base_file = write(tmp, "base.yaml", BASE)
    cand_file = write(tmp, "cand.yaml", cand)
    cases_file = write(tmp, "cases.yaml", {"cases": cases}) if cases is not None else None
    return run_diff(base_file, cand_file, cases_file)


def kinds(report: Any) -> set[str]:
    return {s.kind for s in report.static}


def by_name(report: Any) -> dict[str, Any]:
    return {c.case.name: c for c in report.cases}


def cli(*args: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    return main(list(args), stdout=out, stderr=err), out.getvalue(), err.getvalue()


# --- hardening and relaxation ------------------------------------------------------------


def test_identical_policies_change_nothing(tmp_path: Path) -> None:
    report = run(tmp_path, BASE)
    assert report.changed == () and report.static == ()
    assert report.tripped(GATES) == []


def test_removing_a_row_filter_is_detected_statically_and_per_case(tmp_path: Path) -> None:
    report = run(tmp_path, candidate(row_filters=None))
    assert "filter-removed" in kinds(report)
    assert "filter-removed" in by_name(report)["invoices"].changes
    assert "filter-removed" in report.tripped(["filter-removed"])


def test_unmasking_a_column(tmp_path: Path) -> None:
    report = run(tmp_path, candidate(masked_columns=None))
    assert "mask-removed" in kinds(report)
    assert "mask-removed" in by_name(report)["contact"].changes
    assert report.tripped(["mask-removed"]) == ["mask-removed"]


def test_unhiding_a_column_opens_a_denied_query(tmp_path: Path) -> None:
    report = run(tmp_path, candidate(hidden_columns=None))
    assert "hidden-removed" in kinds(report)
    case = by_name(report)["tax id"]
    assert (case.base.decision, case.candidate.decision) == ("deny", "allow")
    assert "newly-allowed" in case.changes
    assert set(report.tripped(["newly-allowed", "hidden-removed"])) == {
        "newly-allowed",
        "hidden-removed",
    }


def test_raising_max_rows_and_dropping_it(tmp_path: Path) -> None:
    raised = run(tmp_path, candidate(max_rows=1000))
    assert "limit-raised" in kinds(raised) and "limit-raised" in by_name(raised)["contact"].changes
    assert "limit-raised" in run(tmp_path, candidate(max_rows=None)).tripped(["limit-raised"])
    lowered = run(tmp_path, candidate(max_rows=10))
    assert "limit-lowered" in kinds(lowered) and lowered.tripped(["limit-raised"]) == []


def test_allowing_a_denied_function(tmp_path: Path) -> None:
    report = run(tmp_path, candidate(denied_functions=["pg_read_file"]))
    assert "function-allowed" in kinds(report)
    assert "newly-allowed" in by_name(report)["sleep"].changes


def test_tables_required_filters_and_aggregates(tmp_path: Path) -> None:
    report = run(
        tmp_path,
        candidate(
            tables=["invoices", "customers", "salaries", "refunds"],
            required_filters={},
            aggregate_only={"salaries": 2},
        ),
    )
    assert {"table-added", "required-filter-removed", "aggregate-weakened"} <= kinds(report)
    narrowed = run(
        tmp_path,
        candidate(tables=["invoices", "salaries"], hidden_columns=None, masked_columns=None),
    )
    assert "table-removed" in kinds(narrowed)
    assert "newly-denied" in by_name(narrowed)["contact"].changes
    assert narrowed.tripped(["newly-denied"]) == ["newly-denied"]


def test_a_rewrite_only_change_shows_the_sql_diff_and_trips_no_safety_gate(tmp_path: Path) -> None:
    report = run(
        tmp_path,
        candidate(row_filters={"invoices": "branch_id IN ({user.branches}) AND total >= 0"}),
    )
    case = by_name(report)["invoices"]
    assert "rewritten" in case.changes and "filter-removed" not in case.changes
    assert "filter-changed" in kinds(report)
    assert report.tripped(["newly-allowed", "filter-removed", "mask-removed"]) == []
    assert report.tripped(["any-change"]) == ["any-change"]
    data = to_dict(report)
    assert "branch_id" in next(c for c in data["cases"] if c["name"] == "invoices")["sql_diff"]


def test_an_added_filter_or_mask_is_reported_but_is_not_a_relaxation(tmp_path: Path) -> None:
    report = run(
        tmp_path,
        candidate(masked_columns={"customers.email": "partial", "customers.name": "redact"}),
    )
    assert "mask-added" in kinds(report)
    assert report.tripped(["mask-removed", "newly-allowed"]) == []


def test_the_advice_score_change_is_reported(tmp_path: Path) -> None:
    base = {**BASE, "advice": {}}
    cand = {**BASE, "advice": {"weights": {"no-row-bound": 0}}}
    report = run_diff(
        write(tmp_path, "b.yaml", base),
        write(tmp_path, "c.yaml", cand),
        write(tmp_path, "k.yaml", {"cases": [{"sql": "SELECT name FROM customers"}]}),
    )
    case = report.cases[0]
    assert case.base.score is not None and case.candidate.score is not None
    assert case.candidate.score > case.base.score and "score-changed" in case.changes


# --- policy sets -------------------------------------------------------------------------


def test_policy_sets_run_each_case_under_its_role(tmp_path: Path) -> None:
    base = {
        "base": BASE,
        "roles": {"analyst": {}, "support": {"add": {"hidden_columns": ["customers.name"]}}},
    }
    cand = {
        "base": BASE,
        "roles": {
            "analyst": {"masked_columns": {}},
            "support": {"add": {"hidden_columns": ["customers.name"]}},
        },
    }
    cases = [
        {"name": "a", "role": "analyst", "sql": "SELECT email FROM customers"},
        {"name": "s", "role": "support", "sql": "SELECT email FROM customers"},
    ]
    report = run_diff(
        write(tmp_path, "b.yaml", base),
        write(tmp_path, "c.yaml", cand),
        write(tmp_path, "k.yaml", {"cases": cases}),
    )
    assert "mask-removed" in by_name(report)["a"].changes
    assert by_name(report)["s"].changes == ()
    assert all(s.role == "analyst" for s in report.static)


def test_roles_added_and_removed(tmp_path: Path) -> None:
    base = {"base": BASE, "roles": {"a": {}, "b": {}}}
    cand = {"base": BASE, "roles": {"a": {}, "c": {}}}
    report = run_diff(write(tmp_path, "b.yaml", base), write(tmp_path, "c.yaml", cand), None)
    assert {(s.kind, s.role) for s in report.static} == {("role-removed", "b"), ("role-added", "c")}


def test_role_mistakes_are_errors(tmp_path: Path) -> None:
    sets = write(tmp_path, "s.yaml", {"base": BASE, "roles": {"a": {}}})
    plain = write(tmp_path, "p.yaml", BASE)
    with pytest.raises(DiffError, match="policies or both policy sets"):
        run_diff(plain, sets, None)
    needs_role = write(tmp_path, "k1.yaml", {"cases": [{"sql": "SELECT 1"}]})
    with pytest.raises(DiffError, match="needs a role"):
        run_diff(sets, sets, needs_role)
    unknown = write(tmp_path, "k2.yaml", {"cases": [{"sql": "SELECT 1", "role": "zzz"}]})
    with pytest.raises(DiffError, match="does not have"):
        run_diff(sets, sets, unknown)
    stray = write(tmp_path, "k3.yaml", {"cases": [{"sql": "SELECT 1", "role": "a"}]})
    with pytest.raises(DiffError, match="not a policy set"):
        run_diff(plain, plain, stray)


# --- inputs ------------------------------------------------------------------------------


def test_test_files_are_accepted_and_their_expectations_ignored(tmp_path: Path) -> None:
    path = write(
        tmp_path,
        "t.yaml",
        {
            "cases": [
                {"name": "x", "sql": "SELECT 1", "expect": "reject", "violation": "not_a_query"}
            ]
        },
    )
    assert load_cases(path)[0].name == "x"


def test_jsonl_and_sql_files(tmp_path: Path) -> None:
    jsonl = tmp_path / "c.jsonl"
    jsonl.write_text('{"sql": "SELECT 1", "name": "one"}\n\n{"sql": "SELECT 2"}\n')
    assert [c.name for c in load_cases(jsonl)] == ["one", "case 3"]
    plain = tmp_path / "c.sql"
    plain.write_text("-- a comment\nSELECT 1\n\nSELECT 2\n")
    assert [c.sql for c in load_cases(plain)] == ["SELECT 1", "SELECT 2"]


@pytest.mark.parametrize(
    "bad",
    [
        {"cases": []},
        {"cases": [{"sql": ""}]},
        {"cases": [{"sql": "SELECT 1", "bogus": 1}]},
        {"cases": [{"sql": "SELECT 1", "context": "x"}]},
        {"cases": ["SELECT 1"]},
    ],
)
def test_bad_case_files_are_errors(tmp_path: Path, bad: Any) -> None:
    with pytest.raises(DiffError):
        load_cases(write(tmp_path, "bad.yaml", bad))


def test_no_cases_still_compares_the_policies(tmp_path: Path) -> None:
    report = run(tmp_path, candidate(max_rows=1000), cases=None)
    assert report.cases == () and "limit-raised" in kinds(report)


# --- output and the CLI ------------------------------------------------------------------


def files(tmp: Path, cand: dict[str, Any]) -> list[str]:
    return [
        "diff",
        "--base",
        str(write(tmp, "base.yaml", BASE)),
        "--candidate",
        str(write(tmp, "cand.yaml", cand)),
        str(write(tmp, "cases.yaml", {"cases": CASES})),
    ]


def test_exit_codes_follow_the_gates(tmp_path: Path) -> None:
    args = files(tmp_path, candidate(masked_columns=None))
    assert cli(*args)[0] == 0  # no --fail-on: report only
    assert cli(*args, "--fail-on", "mask-removed")[0] == 1
    assert cli(*args, "--fail-on", "newly-denied")[0] == 0
    code, _out, err = cli(*args, "--fail-on", "nonsense")
    assert code == 2 and "unknown --fail-on gate" in err
    same = files(tmp_path, BASE)
    assert cli(*same, "--fail-on", "any-change")[0] == 0


def test_usage_errors_are_clean(tmp_path: Path) -> None:
    code, _out, err = cli("diff", "--base", "/nope.yaml", "--candidate", "/nope.yaml")
    assert code == 2 and "Traceback" not in err


def test_json_output_follows_the_published_schema(tmp_path: Path) -> None:
    code, out, _err = cli(*files(tmp_path, candidate(hidden_columns=None)), "--format", "json")
    assert code == 0
    data = json.loads(out)
    schema = json.loads(Path("schema/policy-diff-v1.schema.json").read_text())
    assert set(schema["required"]) <= set(data) and data["schema_version"] == 1
    for case in data["cases"]:
        assert set(schema["properties"]["cases"]["items"]["required"]) <= set(case)
    try:
        import jsonschema  # noqa: PLC0415 - stronger check when it is installed
    except ImportError:
        return
    jsonschema.validate(data, schema)


def test_redact_replaces_literals_everywhere(tmp_path: Path) -> None:
    cases = [{"name": "t", "sql": "SELECT rfc FROM customers WHERE rfc = 'XAXX010101000'"}]
    args = [
        "diff",
        "--base",
        str(write(tmp_path, "b.yaml", BASE)),
        "--candidate",
        str(write(tmp_path, "c.yaml", candidate(hidden_columns=None))),
        str(write(tmp_path, "k.yaml", {"cases": cases})),
        "--format",
        "json",
    ]
    plain = cli(*args)[1]
    redacted = cli(*args, "--redact")[1]
    assert "XAXX010101000" in plain and "XAXX010101000" not in redacted
    assert json.loads(redacted)["redacted"] is True
    assert "XAXX010101000" not in cli(*args[:-2], "--redact")[1]  # text output too


def test_markdown_lists_changes_and_survives_backticks(tmp_path: Path) -> None:
    code, out, _err = cli(*files(tmp_path, candidate(hidden_columns=None)), "--format", "md")
    assert code == 0 and out.startswith("## Policy diff")
    assert "| Role | Change | Detail |" in out and "`hidden-removed`" in out
    assert "Now runs:" in out  # a newly allowed query shows the SQL that would run


def test_text_output_for_a_newly_allowed_query_shows_what_runs(tmp_path: Path) -> None:
    _code, out, _err = cli(*files(tmp_path, candidate(hidden_columns=None)))
    assert "CHANGED tax id: newly-allowed" in out and "now runs: SELECT rfc FROM customers" in out


# --- the example for CI ------------------------------------------------------------------

EXAMPLE = Path(__file__).parents[1] / "examples" / "policy-diff"


def test_the_example_fixtures_trip_the_gates_they_advertise() -> None:
    args = [
        "diff",
        "--base",
        str(EXAMPLE / "base.yaml"),
        "--candidate",
        str(EXAMPLE / "candidate.yaml"),
        str(EXAMPLE / "cases.yaml"),
        "--format",
        "json",
        "--fail-on",
        "filter-removed,mask-removed",
    ]
    code, out, _err = cli(*args)
    assert code == 1
    data = json.loads(out)
    assert data["gates_tripped"] == ["filter-removed", "mask-removed"]
    names = {c["name"]: c["changes"] for c in data["cases"]}
    assert "filter-removed" in names["total per branch"]
    assert "mask-removed" in names["customer contact"]
    assert names["tax id stays hidden"] == []


def test_the_example_workflow_only_uses_real_gates() -> None:
    workflow = yaml.safe_load((EXAMPLE / "workflow.yml").read_text(encoding="utf-8"))
    command = workflow["jobs"]["diff"]["steps"][-1]["run"]
    flag = command.split("--fail-on")[1].split()[0]
    assert set(flag.split(",")) <= set(GATES)
    assert "--redact" in command
