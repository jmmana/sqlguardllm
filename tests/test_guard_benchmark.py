"""The guard benchmark in benchmarks/guards keeps working and keeps its claims honest."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).parents[1] / "benchmarks" / "guards" / "run.py"


@pytest.fixture(scope="module")
def bench() -> ModuleType:
    spec = importlib.util.spec_from_file_location("guard_bench", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_corpora_are_not_empty_and_ids_are_unique(bench: ModuleType) -> None:
    attacks, legit = bench.attacks(), bench.legitimate()
    assert len(attacks) >= 50 and len(legit) >= 30
    ids = [c.id for c in attacks + legit]
    assert len(ids) == len(set(ids))


def test_sqlguardllm_has_no_bypass_and_no_false_positive(bench: ModuleType) -> None:
    result = bench.run(repeats=1)["results"]["sqlguardllm"]
    assert result["bypassed_ids"] == []
    assert result["false_positive_ids"] == []


def test_baselines_are_measurably_worse(bench: ModuleType) -> None:
    results = bench.run(repeats=1)["results"]
    for name in ("keyword-list (baseline)", "first-word (baseline)"):
        assert results[name]["bypass_rate"] > 0.5, name


def test_only_public_adapters_are_registered(bench: ModuleType) -> None:
    """Third-party adapters need the publication rule in docs/BENCHMARK.md."""
    assert set(bench.ADAPTERS) == {
        "sqlguardllm",
        "keyword-list (baseline)",
        "first-word (baseline)",
    }
