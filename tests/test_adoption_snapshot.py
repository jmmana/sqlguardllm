import json
import runpy
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "scripts" / "adoption_snapshot.py"


def test_nuget_falls_back_to_the_exact_package(monkeypatch: pytest.MonkeyPatch) -> None:
    collect = runpy.run_path(str(SCRIPT))["nuget_downloads"]
    calls: list[str] = []

    def get_json(url: str) -> dict[str, list[dict[str, str | int]]]:
        calls.append(url)
        if len(calls) == 1:
            return {"data": [{"id": "SqlGuardLlm.Extensions", "totalDownloads": 500}]}
        return {"data": [{"id": "SQLGUARDLLM", "totalDownloads": 42}]}

    monkeypatch.setitem(collect.__globals__, "get_json", get_json)
    assert collect() == 42
    assert len(calls) == 2 and calls[0] != calls[1]
    assert all("q=packageid%3ASqlGuardLlm" in url for url in calls)


def test_nuget_takes_the_larger_count_of_the_two_replicas(monkeypatch: pytest.MonkeyPatch) -> None:
    collect = runpy.run_path(str(SCRIPT))["nuget_downloads"]
    counts = iter([497, 730])  # one replica stalled, the other caught up with nuget.org
    monkeypatch.setitem(
        collect.__globals__,
        "get_json",
        lambda url: {"data": [{"id": "SqlGuardLlm", "totalDownloads": next(counts)}]},
    )
    assert collect() == 730


def test_invalid_count_is_reported_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    collect = runpy.run_path(str(SCRIPT))["nuget_downloads"]
    monkeypatch.setitem(
        collect.__globals__,
        "get_json",
        lambda url: {"data": [{"id": "SqlGuardLlm", "totalDownloads": -1}]},
    )
    with pytest.raises(ValueError, match="download count unavailable"):
        collect()


def test_90_day_comparison_stays_on_first_eligible_snapshot() -> None:
    script = runpy.run_path(str(SCRIPT))
    baseline = script["BASELINE"]
    before = {**baseline, "date": "2027-02-26", "stars": 12}
    milestone = {**baseline, "date": "2027-03-01", "stars": 14, "nuget": 25}
    later = {**milestone, "date": "2027-03-08", "stars": 20}

    pending = script["render"]([baseline, before])
    assert "Waiting for the first snapshot on or after **2027-02-27**" in pending
    dashboard = script["render"]([baseline, before, milestone, later])
    assert "Milestone snapshot **2027-03-01**" in dashboard
    assert "| Stars | 9 | 14 | +5 |" in dashboard
    assert "| NuGet downloads | — | 25 | — |" in dashboard


def test_rolling_history_retains_the_baseline_and_milestone() -> None:
    script = runpy.run_path(str(SCRIPT))
    baseline = script["BASELINE"]
    target = date.fromisoformat(script["MILESTONE_DATE"])
    milestone = {**baseline, "date": target.isoformat(), "stars": 12}
    recent = [
        {**baseline, "date": (target + timedelta(days=day)).isoformat()} for day in range(1, 370)
    ]
    retained = script["retain_snapshots"]([baseline, milestone, *recent])
    assert retained == [baseline, milestone, *recent[-365:]]


def test_partial_capture_keeps_only_same_day_values() -> None:
    script = runpy.run_path(str(SCRIPT))
    record = script["record_snapshot"]
    first = {**script["BASELINE"], "nuget": 37, "contributors": 1}
    history = {first["date"]: first}
    second = {**first, "nuget": None, "contributors": 0, "pypi": "unavailable"}
    record(history, second)
    merged = history[first["date"]]
    assert merged["nuget"] == 37
    assert merged["contributors"] == 0
    assert merged["pypi"] == first["pypi"]

    changed_window = {**second, "npm": None, "npm_window": "different window"}
    record(history, changed_window)
    assert history[first["date"]]["npm"] is None

    later = {**second, "date": "2026-11-30"}
    record(history, later)
    assert history[later["date"]]["nuget"] is None
    assert history[later["date"]]["pypi"] is None


def test_restored_history_preserves_baseline_and_combines_daily_captures(tmp_path: Path) -> None:
    script = runpy.run_path(str(SCRIPT))
    baseline = script["BASELINE"]
    day = "2027-02-27"
    restored = {**baseline, "date": day, "stars": 31, "nuget": 44}
    previous = tmp_path / "adoption-history.json"
    previous.write_text(
        json.dumps(
            [
                {**baseline, "date": "2026-11-28", "stars": 1},
                {**baseline, "stars": 25},
                restored,
                {"date": day, "stars": 32, "npm_window": restored["npm_window"]},
            ]
        ),
        encoding="utf-8",
    )

    history = script["load_history"](previous)
    assert history == {baseline["date"]: baseline, day: {**restored, "stars": 32}}
    assert "| Stars | 9 | 32 | +23 |" in script["render"](list(history.values()))


def test_restored_history_rejects_noncanonical_dates(tmp_path: Path) -> None:
    script = runpy.run_path(str(SCRIPT))
    previous = tmp_path / "adoption-history.json"
    previous.write_text(json.dumps([{"date": "20270227"}]), encoding="utf-8")

    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        script["load_history"](previous)


def test_new_adoption_capture_counts_verified_integration_evidence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    script = runpy.run_path(str(SCRIPT))
    collect = script["collect"]
    monkeypatch.setitem(collect.__globals__, "measure", lambda _label, _read: None)
    capture = collect(datetime(2026, 12, 3, tzinfo=timezone.utc))
    assert capture["integrations"] == 2
    assert script["BASELINE"]["integrations"] is None
    dashboard = script["render"]([script["BASELINE"], capture])
    assert "| Verified integrations | 2 |" in dashboard
    assert "[LangChain](https://github.com/jmmana/sqlguardllm/issues/169)" in dashboard
    assert "[Provider catalog](" + script["LANGCHAIN_CATALOG"] + ")" in dashboard


def test_partial_milestone_reports_which_capture_lacks_each_metric() -> None:
    script = runpy.run_path(str(SCRIPT))
    baseline = script["BASELINE"]
    milestone = {
        **baseline,
        "date": script["MILESTONE_DATE"],
        "stars": None,
        "pypi": None,
        "nuget": 92,
        "integrations": 2,
        "npm_window": "2027-01-28 to 2027-02-26",
    }
    later = {**milestone, "date": "2027-03-01", "stars": 20, "pypi": 2000}

    dashboard = script["render"]([baseline, milestone, later])
    assert (
        "The baseline capture lacks these metrics. NuGet downloads, Verified integrations."
        in dashboard
    )
    assert "The milestone capture lacks these metrics. Stars, PyPI downloads." in dashboard
    assert "| Stars | 9 | — | — |" in dashboard
    assert (
        "2026-10-30 to 2026-11-28 for the baseline and 2027-01-28 to 2027-02-26 for the milestone."
        in dashboard
    )


def test_public_directory_sources_have_distribution_evidence() -> None:
    script = runpy.run_path(str(SCRIPT))
    tracker = (SCRIPT.parents[1] / "docs" / "MCP_DISTRIBUTION.md").read_text(encoding="utf-8")
    for name, url in script["LISTINGS"].items():
        row = next(line for line in tracker.splitlines() if line.startswith(f"| {name} |"))
        assert f"]({url})" in row


def test_published_history_is_used_only_when_artifact_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = runpy.run_path(str(SCRIPT))
    load_history = script["load_history"]
    baseline = script["BASELINE"]
    published = {**baseline, "date": "2026-12-04", "stars": 20}
    calls = []

    def read(url: str) -> list:
        calls.append(url)
        return [baseline, published]

    monkeypatch.setitem(load_history.__globals__, "get_json", read)
    artifact = tmp_path / "adoption-history.json"
    assert load_history(artifact, restore_published=True)[published["date"]] == published
    assert calls == [script["PUBLISHED_HISTORY"]]

    newer = {**published, "date": "2026-12-05", "stars": 21}
    artifact.write_text(json.dumps([baseline, newer]), encoding="utf-8")
    assert load_history(artifact, restore_published=True)[newer["date"]] == newer
    assert calls == [script["PUBLISHED_HISTORY"]]


def test_empty_published_history_fails_before_replacing_captures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    load_history = runpy.run_path(str(SCRIPT))["load_history"]
    monkeypatch.setitem(load_history.__globals__, "get_json", lambda _url: [])

    with pytest.raises(ValueError, match="list of daily captures"):
        load_history(None, restore_published=True)
