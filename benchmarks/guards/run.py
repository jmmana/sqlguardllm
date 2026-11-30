"""Public benchmark of SQL guards for LLM agents (docs/BENCHMARK.md).

A thin wrapper around ``python -m sqlguardllm.bench``: it runs the built-in validators
(sqlguardllm and two keyword baselines) over the packaged corpus. Run the module directly to
measure your own validator.

Publication rule: adapters for third-party validators, and their results, belong here only when
every finding behind them is already public (published advisory, public upstream issue or a
released fix), or 90 days after the maintainers acknowledged a private report. Everything else
stays out of this repository. Authors of other validators publish their own results.

Usage::

    uv run python benchmarks/guards/run.py                   # markdown table
    uv run python benchmarks/guards/run.py --json out.json   # also save the numbers
"""

from __future__ import annotations

import sys
from typing import Any

from sqlguardllm.bench import load_corpus, main
from sqlguardllm.bench.adapters import BUILTIN_ADAPTERS, builtin_adapter
from sqlguardllm.bench.runner import evaluate

ADAPTERS = BUILTIN_ADAPTERS


def attacks() -> list[Any]:
    return list(load_corpus().attacks)


def legitimate() -> list[Any]:
    return list(load_corpus().legitimate)


def run(repeats: int = 5) -> dict[str, Any]:
    corpus = load_corpus()
    results = {name: evaluate(builtin_adapter(name), corpus, repeats) for name in ADAPTERS}
    return {"results": results}


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
