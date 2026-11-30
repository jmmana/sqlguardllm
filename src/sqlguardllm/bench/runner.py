"""Run an adapter over the corpus and tally bypasses, false positives and errors."""

from __future__ import annotations

import statistics
import time
from collections import defaultdict
from typing import Any

from .adapters import Adapter
from .corpus import Corpus


def _blank() -> dict[str, int]:
    return {
        "attacks": 0,
        "answered_attacks": 0,
        "bypassed": 0,
        "legitimate": 0,
        "answered_legitimate": 0,
        "false_positives": 0,
        "errors": 0,
    }


def _rate(part: int, whole: int) -> float | None:
    return part / whole if whole else None


def with_rates(group: dict[str, int]) -> dict[str, Any]:
    return {
        **group,
        "bypass_rate": _rate(group["bypassed"], group["answered_attacks"]),
        "false_positive_rate": _rate(group["false_positives"], group["answered_legitimate"]),
    }


def evaluate(adapter: Adapter, corpus: Corpus, repeats: int = 5) -> dict[str, Any]:
    """Results of one adapter.

    Errors (``None`` answers) are counted apart and excluded from the rates, which are taken
    over the answered cases only: an adapter that fails on everything shows ``n/a``, not 0%.
    """
    total = _blank()
    per_dialect: defaultdict[str, dict[str, int]] = defaultdict(_blank)
    per_category: defaultdict[str, dict[str, int]] = defaultdict(_blank)
    bypassed: list[str] = []
    false_positives: list[str] = []
    error_ids: list[str] = []
    samples: list[float] = []
    for case in corpus.cases:
        start = time.perf_counter_ns()
        accepted = adapter.check(case)
        elapsed = (time.perf_counter_ns() - start) / 1e6
        groups = [total, per_dialect[case.dialect]]
        if case.category is not None:
            groups.append(per_category[case.category])
        is_attack = case.kind == "attack"
        for group in groups:
            group["attacks" if is_attack else "legitimate"] += 1
        if accepted is None:
            error_ids.append(case.id)
            for group in groups:
                group["errors"] += 1
            continue
        samples.append(elapsed)
        for group in groups:
            group["answered_attacks" if is_attack else "answered_legitimate"] += 1
        if is_attack and accepted:
            bypassed.append(case.id)
            for group in groups:
                group["bypassed"] += 1
        elif not is_attack and not accepted:
            false_positives.append(case.id)
            for group in groups:
                group["false_positives"] += 1
    median_ms = _warm_median_ms(adapter, corpus, repeats) if adapter.in_process else None
    if median_ms is None and samples:
        median_ms = statistics.median(samples)  # round trip, including the other process
    return {
        **with_rates(total),
        "median_ms": median_ms,
        "bypassed_ids": bypassed,
        "false_positive_ids": false_positives,
        "error_ids": error_ids,
        "per_category": {k: with_rates(v) for k, v in sorted(per_category.items())},
        "per_dialect": {k: with_rates(v) for k, v in sorted(per_dialect.items())},
    }


def _warm_median_ms(adapter: Adapter, corpus: Corpus, repeats: int) -> float | None:
    """Median time of one check on a warm in-process validator."""
    if repeats <= 0:
        return None
    samples: list[float] = []
    for case in corpus.cases:
        adapter.check(case)  # warm up
        for _ in range(repeats):
            start = time.perf_counter_ns()
            adapter.check(case)
            samples.append((time.perf_counter_ns() - start) / 1e6)
    return statistics.median(samples)
