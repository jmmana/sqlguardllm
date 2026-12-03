import runpy
from datetime import date, timedelta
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
