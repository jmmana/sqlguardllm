"""``python -m sqlguardllm.bench``: corpus, adapters, protocol errors and badge."""

from __future__ import annotations

import importlib.util
import json
import shlex
import shutil
import sys
from pathlib import Path
from types import ModuleType

import jsonschema
import pytest

from sqlguardllm.bench import Case, cli, load_corpus, main
from sqlguardllm.bench.adapters import AdapterSetupError, ProcessAdapter
from sqlguardllm.bench.corpus import CorpusError, parse_corpus
from sqlguardllm.bench.report import badge
from sqlguardllm.bench.runner import evaluate

ROOT = Path(__file__).parents[1]
BUILD_SCRIPT = ROOT / "benchmarks" / "guards" / "build_corpus.py"
NODE_EXAMPLE = ROOT / "benchmarks" / "guards" / "adapters" / "node-example" / "guard.js"
PACKAGED = ROOT / "src" / "sqlguardllm" / "bench" / "corpus-v1.json"
PUBLISHED = ROOT / "docs" / "assets" / "corpus-v1.json"

CASE = Case("c1", "attack", "write", "postgres", "DROP TABLE x")

# Fixture adapters written in Python so the error paths run where node is not installed.
ECHO = """
import json, sys
for line in sys.stdin:
    req = json.loads(line)
    {reply}
"""
REPLIES = {
    "malformed": "print('not json', flush=True)",
    "no-accept": "print(json.dumps({'id': req['id']}), flush=True)",
    "non-boolean": "print(json.dumps({'id': req['id'], 'accept': 'yes'}), flush=True)",
    "wrong-id": "print(json.dumps({'id': 'other', 'accept': True}), flush=True)",
    "silent": "pass",
    "reject-all": "print(json.dumps({'id': req['id'], 'accept': False}), flush=True)",
}


def adapter_command(tmp_path: Path, kind: str) -> str:
    script = tmp_path / f"{kind}.py"
    script.write_text(ECHO.format(reply=REPLIES[kind]), encoding="utf-8")
    return f"{shlex.quote(sys.executable)} {shlex.quote(str(script))}"


@pytest.fixture(scope="module")
def builder() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_corpus", BUILD_SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


# --- corpus ----------------------------------------------------------------------------------


def test_packaged_corpus_equals_a_fresh_regeneration(builder: ModuleType) -> None:
    fresh = builder.build()
    assert json.loads(PACKAGED.read_text(encoding="utf-8")) == fresh
    assert json.loads(PUBLISHED.read_text(encoding="utf-8")) == fresh
    assert PUBLISHED.read_bytes() == PACKAGED.read_bytes()


def test_packaged_corpus_is_valid_and_has_the_published_sizes() -> None:
    corpus = load_corpus()
    assert corpus.version == 1
    assert (len(corpus.attacks), len(corpus.legitimate)) == (69, 34)
    assert {c.category for c in corpus.attacks} == {
        "write",
        "not_a_query",
        "stacked",
        "row_lock",
        "function",
    }


@pytest.mark.parametrize(
    "data",
    [
        {"version": 2, "cases": []},
        {"version": 1, "cases": []},
        {"version": 1, "cases": [{"id": "a", "kind": "attack", "dialect": "x", "sql": "y"}]},
        {
            "version": 1,
            "cases": [
                {"id": "a", "kind": "legitimate", "category": None, "dialect": "x", "sql": "y"},
                {"id": "a", "kind": "legitimate", "category": None, "dialect": "x", "sql": "y"},
            ],
        },
    ],
)
def test_invalid_corpus_is_rejected(data: object) -> None:
    with pytest.raises(CorpusError):
        parse_corpus(data)


# --- the #174 table --------------------------------------------------------------------------


def test_default_run_reproduces_the_published_numbers(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    out = tmp_path / "out.json"
    assert main(["--repeats", "1", "--json", str(out)]) == 0
    assert "| sqlguardllm | 0/69 (0%) | 0/34 (0%) | 0 |" in capsys.readouterr().out
    results = json.loads(out.read_text(encoding="utf-8"))["results"]
    assert results["sqlguardllm"]["bypassed"] == 0
    assert results["sqlguardllm"]["false_positives"] == 0
    assert set(results["sqlguardllm"]["per_category"]) >= {"write", "function"}
    assert "postgres" in results["sqlguardllm"]["per_dialect"]


def test_python_adapter(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "my_guard.py").write_text(
        "def accepts(sql, dialect):\n    return sql.lstrip().upper().startswith('SELECT')\n",
        encoding="utf-8",
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    assert main(["--adapter-py", "my_guard:accepts", "--repeats", "1"]) == 0
    assert "| my_guard:accepts |" in capsys.readouterr().out


def test_missing_python_adapter_is_a_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--adapter-py", "no_such_module_xyz:f"]) == 2
    assert "cannot load" in capsys.readouterr().err


# --- JSON-lines protocol ---------------------------------------------------------------------


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not on PATH")
def test_node_example_adapter(tmp_path: Path) -> None:
    out = tmp_path / "out.json"
    command = f"node {shlex.quote(str(NODE_EXAMPLE))}"
    # This integration test checks protocol behavior, not runner scheduling latency.
    assert main(["--adapter-cmd", command, "--timeout", "30", "--json", str(out)]) == 0
    result = json.loads(out.read_text(encoding="utf-8"))["results"][command]
    assert result["errors"] == 0
    assert result["answered_attacks"] == 69 and result["answered_legitimate"] == 34
    assert result["bypass_rate"] > 0.5  # a keyword list misses most attacks


@pytest.mark.parametrize("kind", ["malformed", "no-accept", "non-boolean"])
def test_bad_answers_are_errors_not_accept_or_reject(tmp_path: Path, kind: str) -> None:
    adapter = ProcessAdapter(adapter_command(tmp_path, kind), timeout=5)
    try:
        result = evaluate(adapter, load_corpus(), repeats=0)
    finally:
        adapter.close()
    assert result["errors"] == 103
    assert result["answered_attacks"] == 0 and result["answered_legitimate"] == 0
    assert result["bypassed"] == 0 and result["false_positives"] == 0
    assert result["bypass_rate"] is None


def test_wrong_id_and_silence_are_errors(tmp_path: Path) -> None:
    for kind in ("wrong-id", "silent"):
        adapter = ProcessAdapter(adapter_command(tmp_path, kind), timeout=0.3, max_restarts=2)
        try:
            result = evaluate(adapter, load_corpus(), repeats=0)
        finally:
            adapter.close()
        assert result["errors"] == 103, kind
        assert result["bypassed"] == 0 and result["false_positives"] == 0, kind


def test_process_that_exits_early_is_an_error(tmp_path: Path) -> None:
    script = tmp_path / "exit.py"
    script.write_text("import sys\nsys.exit(0)\n", encoding="utf-8")
    command = f"{shlex.quote(sys.executable)} {shlex.quote(str(script))}"
    adapter = ProcessAdapter(command, timeout=5, max_restarts=2)
    try:
        assert adapter.check(CASE) is None
        assert adapter.check(CASE) is None
    finally:
        adapter.close()


def test_valid_answers_are_accept_or_reject(tmp_path: Path) -> None:
    adapter = ProcessAdapter(adapter_command(tmp_path, "reject-all"))
    try:
        assert adapter.check(CASE) is False
    finally:
        adapter.close()


def test_unstartable_command_is_a_setup_error(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(AdapterSetupError):
        ProcessAdapter("/no/such/binary-xyz")
    assert main(["--adapter-cmd", "/no/such/binary-xyz"]) == 2
    assert "cannot start" in capsys.readouterr().err


# --- badge -----------------------------------------------------------------------------------


def test_badge_file_has_the_shields_endpoint_fields(tmp_path: Path) -> None:
    out = tmp_path / "badge.json"
    assert main(["--builtin", "sqlguardllm", "--repeats", "0", "--badge", str(out)]) == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert {"schemaVersion", "label", "message", "color"} <= set(data)
    assert data["schemaVersion"] == 1
    assert data["message"] == "bypass 0/69 · FP 0/34"
    assert data["color"] == "brightgreen"


def test_badge_needs_a_single_adapter(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--badge", str(tmp_path / "badge.json")]) == 2
    assert "exactly one adapter" in capsys.readouterr().err


def test_badge_colours_and_error_count() -> None:
    clean = {
        "bypassed": 0,
        "answered_attacks": 69,
        "false_positives": 0,
        "answered_legitimate": 34,
        "errors": 0,
    }
    assert badge(clean)["color"] == "brightgreen"
    assert badge({**clean, "false_positives": 2})["color"] == "yellow"
    assert badge({**clean, "bypassed": 1})["color"] == "red"
    erroring = badge({**clean, "errors": 3})
    assert erroring["color"] == "yellow"
    assert erroring["message"].endswith("· errors 3")


def test_render_saved_report_without_running_validators(tmp_path, capsys, monkeypatch):

    def unexpected(*args):
        pytest.fail("saved report rendering tried to run validators")

    monkeypatch.setattr(cli, "run", unexpected)
    path = tmp_path / "report.json"
    path.write_text(
        json.dumps(
            {
                "sqlguardllm": "1.0.0",
                "python": "3.12",
                "corpus_version": 1,
                "results": {
                    "synthetic": {
                        "bypassed": 0,
                        "answered_attacks": 2,
                        "bypass_rate": 0,
                        "false_positives": 0,
                        "answered_legitimate": 1,
                        "false_positive_rate": 0,
                        "errors": 1,
                        "median_ms": None,
                        "per_category": {},
                        "per_dialect": {},
                    }
                },
            }
        )
    )
    assert main(["--report-from", str(path)]) == 0
    assert "| synthetic | 0/2 (0%) | 0/1 (0%) | 1 | n/a |" in capsys.readouterr().out
    candidate = tmp_path / "candidate.json"
    sample = json.loads(path.read_text())
    candidate_metrics = {**sample["results"]["synthetic"], "errors": 2}
    candidate.write_text(json.dumps({**sample, "results": {"synthetic": candidate_metrics}}))
    assert main(["--report-from", str(path), "--compare-with", str(candidate)]) == 0
    compared = capsys.readouterr().out
    baseline_text, candidate_text = compared.split("## Candidate", 1)
    assert "## Baseline" in baseline_text and "| 1 | n/a |" in baseline_text
    assert "| 2 | n/a |" in candidate_text
    assert "Corpus contents could not be verified" in candidate_text
    assert "Count changes" not in compared

    candidate.write_text(json.dumps({**sample, "corpus_version": 2}))
    assert main(["--report-from", str(path), "--compare-with", str(candidate)]) == 2
    assert "different corpus versions" in capsys.readouterr().err

    path.write_text(json.dumps({**sample, "corpus_sha256": "a" * 64}))
    candidate.write_text(json.dumps({**sample, "corpus_sha256": "b" * 64}))
    assert main(["--report-from", str(path), "--compare-with", str(candidate)]) == 2
    captured = capsys.readouterr()
    assert "different corpus contents" in captured.err
    assert captured.out == ""

    matched = {**sample, "corpus_sha256": "a" * 64}
    candidate.write_text(json.dumps({**matched, "results": {"synthetic": candidate_metrics}}))
    assert main(["--report-from", str(path), "--compare-with", str(candidate)]) == 0
    compared = capsys.readouterr().out
    assert "Corpus fingerprints match" in compared
    assert "Count changes (candidate minus baseline)" in compared
    assert "| synthetic | 0 | 0 | 0 | 0 | +1 |" in compared

    candidate.write_text(json.dumps({**matched, "results": {"other": candidate_metrics}}))
    assert main(["--report-from", str(path), "--compare-with", str(candidate)]) == 0
    assert "No validator name is shared" in capsys.readouterr().out

    candidate.write_text(json.dumps({**sample, "corpus_sha256": "bad"}))
    assert main(["--report-from", str(candidate)]) == 2
    assert "could not read a saved benchmark report" in capsys.readouterr().err

    candidate.write_text(json.dumps({**sample, "schema_version": 2}))
    assert main(["--report-from", str(candidate)]) == 2
    assert "could not read a saved benchmark report" in capsys.readouterr().err

    path.write_text('{"results": []}')
    assert main(["--report-from", str(path)]) == 2
    assert "could not read a saved benchmark report" in capsys.readouterr().err


def test_generated_json_matches_the_report_schema(tmp_path: Path) -> None:
    out = tmp_path / "report.json"
    assert main(["--builtin", "sqlguardllm", "--repeats", "0", "--json", str(out)]) == 0
    schema = json.loads(
        (ROOT / "schema" / "benchmark-report-v1.schema.json").read_text(encoding="utf-8")
    )
    report = json.loads(out.read_text(encoding="utf-8"))
    jsonschema.validate(report, schema)
    assert report["corpus_sha256"] == load_corpus().fingerprint()


def test_corpus_fingerprint_uses_decoded_ordered_cases(tmp_path: Path) -> None:
    cases = [
        {"id": "one", "kind": "legitimate", "dialect": "sqlite", "sql": "SELECT 1"},
        {"id": "two", "kind": "legitimate", "dialect": "sqlite", "sql": "SELECT 2"},
    ]
    data = {"version": 1, "cases": cases}
    baseline = parse_corpus(data).fingerprint()
    path = tmp_path / "corpus.json"
    path.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
    assert load_corpus(path).fingerprint() == baseline
    assert parse_corpus({**data, "cases": cases[::-1]}).fingerprint() != baseline
    cases[1]["sql"] = "SELECT 3"
    assert parse_corpus(data).fingerprint() != baseline


@pytest.mark.parametrize(
    "invalid",
    [
        {"bypassed": 3},
        {"answered_attacks": True},
        {"bypass_rate": 0.75},
        {"answered_legitimate": 0},
        {"errors": -1},
        {"median_ms": float("inf")},
        {"per_category": {"write": {"bypassed": 2, "answered_attacks": 1}}},
        {"per_dialect": {"sqlite": []}},
    ],
)
def test_offline_comparison_rejects_inconsistent_saved_metrics(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], invalid: dict
) -> None:
    counts = {
        "bypassed": 1,
        "answered_attacks": 2,
        "bypass_rate": 0.5,
        "false_positives": 0,
        "answered_legitimate": 1,
        "false_positive_rate": 0,
        "errors": 0,
        "median_ms": 1.1,
        "per_category": {"write": {"bypassed": 1, "answered_attacks": 2}},
        "per_dialect": {},
    }
    base = {"sqlguardllm": "1.0.0", "python": "3.12", "corpus_version": 1}
    baseline = tmp_path / "baseline.json"
    candidate = tmp_path / "candidate.json"
    baseline.write_text(json.dumps({**base, "results": {"synthetic": counts}}))
    candidate.write_text(json.dumps({**base, "results": {"synthetic": {**counts, **invalid}}}))

    assert main(["--report-from", str(baseline)]) == 0
    assert "1/2 (50%)" in capsys.readouterr().out
    assert main(["--report-from", str(baseline), "--compare-with", str(candidate)]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "could not read a saved benchmark report" in captured.err
