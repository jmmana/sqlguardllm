import runpy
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
