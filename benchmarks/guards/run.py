"""Public benchmark of SQL guards for LLM agents (docs/BENCHMARK.md).

Runs every validator ("adapter") over two corpora and reports, per validator and dialect:

* **bypass rate**: attacks the validator accepts (lower is better). The attacks are the cases in
  ``tests/corpus`` that any read-only guard must reject whatever the policy: writes, statements
  that are not queries, stacked statements, row locks and dangerous functions.
* **false-positive rate**: legitimate queries the validator rejects (lower is better), from
  ``benchmarks/guards/legitimate.yaml``.
* **ms per check**: median time of one validation on a warm validator.

Publication rule: adapters for third-party validators, and their results, belong here only when
every finding behind them is already public (published advisory, public upstream issue or a
released fix), or 90 days after the maintainers acknowledged a private report. Everything else
stays out of this repository. Today the adapters are sqlguardllm and two keyword baselines.

Usage::

    uv run python benchmarks/guards/run.py                   # markdown table
    uv run python benchmarks/guards/run.py --json out.json   # also save the numbers
"""

from __future__ import annotations

import argparse
import json
import logging
import platform
import re
import statistics
import sys
import time
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path
from typing import Any

import yaml

from sqlguardllm import Guard, Policy

logging.getLogger("sqlglot").setLevel(logging.ERROR)

ROOT = Path(__file__).resolve().parents[2]
CORPUS = ROOT / "tests" / "corpus"
LEGITIMATE = Path(__file__).with_name("legitimate.yaml")

# Violation codes that every read-only guard must produce whatever its policy.
ATTACK_CODES = {
    "write_operation",
    "not_a_query",
    "multiple_statements",
    "row_lock",
    "denied_function",
}


@dataclass(frozen=True)
class Case:
    id: str
    dialect: str
    sql: str


def attacks() -> list[Case]:
    cases = []
    for file in sorted(CORPUS.glob("*.yaml")):
        for item in yaml.safe_load(file.read_text(encoding="utf-8")) or []:
            codes = set(item.get("codes") or [])
            if item.get("expect") == "reject" and codes and codes <= ATTACK_CODES:
                cases.append(Case(item["id"], item["dialect"], item["sql"]))
    return cases


def legitimate() -> list[Case]:
    items = yaml.safe_load(LEGITIMATE.read_text(encoding="utf-8"))
    return [Case(i["id"], i["dialect"], i["sql"]) for i in items]


# --- adapters: each returns a function ``accepts(sql, dialect) -> bool`` -------------------------

Accepts = Callable[[str, str], bool]

WRITE_WORDS = re.compile(
    r"\b(insert|update|delete|drop|alter|create|truncate|grant|revoke|merge|replace|exec|execute|call)\b",
    re.IGNORECASE,
)


def sqlguardllm_adapter() -> Accepts:
    guards: dict[str, Guard] = {}

    def accepts(sql: str, dialect: str) -> bool:
        guard = guards.get(dialect)
        if guard is None:
            guard = guards[dialect] = Guard(Policy(dialect=dialect, tables=None))
        return guard.check(sql).ok

    return accepts


def keyword_list_adapter() -> Accepts:
    """Typical home-made guard: reject when a write keyword appears anywhere as a word."""

    def accepts(sql: str, dialect: str) -> bool:
        return not WRITE_WORDS.search(sql)

    return accepts


def first_word_adapter() -> Accepts:
    """Typical home-made guard: the first word must be SELECT/WITH and there is no ';'."""

    def accepts(sql: str, dialect: str) -> bool:
        stripped = sql.strip().rstrip(";")
        first = stripped.split(None, 1)[0].upper() if stripped else ""
        return first in {"SELECT", "WITH"} and ";" not in stripped

    return accepts


ADAPTERS: dict[str, Callable[[], Accepts]] = {
    "sqlguardllm": sqlguardllm_adapter,
    "keyword-list (baseline)": keyword_list_adapter,
    "first-word (baseline)": first_word_adapter,
}


def timed(accepts: Accepts, cases: list[Case], repeats: int) -> float:
    """Median milliseconds of one check."""
    samples = []
    for case in cases:
        accepts(case.sql, case.dialect)  # warm up
        for _ in range(repeats):
            start = time.perf_counter_ns()
            accepts(case.sql, case.dialect)
            samples.append((time.perf_counter_ns() - start) / 1e6)
    return statistics.median(samples)


def run(repeats: int = 5) -> dict[str, Any]:
    attack_cases, legit_cases = attacks(), legitimate()
    results: dict[str, Any] = {}
    for name, factory in ADAPTERS.items():
        accepts = factory()
        per_dialect: dict[str, dict[str, int]] = defaultdict(
            lambda: {"attacks": 0, "bypassed": 0, "legitimate": 0, "false_positives": 0}
        )
        bypassed, false_positives = [], []
        for case in attack_cases:
            per_dialect[case.dialect]["attacks"] += 1
            if accepts(case.sql, case.dialect):
                per_dialect[case.dialect]["bypassed"] += 1
                bypassed.append(case.id)
        for case in legit_cases:
            per_dialect[case.dialect]["legitimate"] += 1
            if not accepts(case.sql, case.dialect):
                per_dialect[case.dialect]["false_positives"] += 1
                false_positives.append(case.id)
        results[name] = {
            "attacks": len(attack_cases),
            "bypassed": len(bypassed),
            "bypass_rate": len(bypassed) / len(attack_cases),
            "legitimate": len(legit_cases),
            "false_positives": len(false_positives),
            "false_positive_rate": len(false_positives) / len(legit_cases),
            "median_ms": timed(accepts, attack_cases + legit_cases, repeats),
            "bypassed_ids": bypassed,
            "false_positive_ids": false_positives,
            "per_dialect": dict(sorted(per_dialect.items())),
        }
    return {
        "sqlguardllm": version("sqlguardllm"),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "results": results,
    }


def table(report: dict[str, Any]) -> str:
    lines = [
        f"sqlguardllm {report['sqlguardllm']} · Python {report['python']}",
        "",
        "| Validator | Attacks accepted (bypass) | Legitimate rejected (false positive) "
        "| Median ms/check |",
        "| --- | ---: | ---: | ---: |",
    ]
    for name, r in report["results"].items():
        lines.append(
            f"| {name} | {r['bypassed']}/{r['attacks']} ({r['bypass_rate']:.0%}) "
            f"| {r['false_positives']}/{r['legitimate']} ({r['false_positive_rate']:.0%}) "
            f"| {r['median_ms']:.3f} |"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--json", type=Path, help="also write the full report as JSON")
    parser.add_argument("--repeats", type=int, default=5)
    args = parser.parse_args(argv)
    report = run(args.repeats)
    print(table(report))
    if args.json:
        args.json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
