"""Generate the versioned benchmark corpus from its sources.

Sources: the read-only attack cases of ``tests/corpus`` (rejected with codes that every
read-only guard must produce whatever its policy) and ``benchmarks/guards/legitimate.yaml``.
Outputs, identical: ``src/sqlguardllm/bench/corpus-v1.json`` (package data) and
``docs/assets/corpus-v1.json`` (served by the docs site).

Usage::

    uv run python benchmarks/guards/build_corpus.py          # regenerate both files
    uv run python benchmarks/guards/build_corpus.py --check  # fail when they are stale
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
CORPUS = ROOT / "tests" / "corpus"
LEGITIMATE = Path(__file__).with_name("legitimate.yaml")
OUTPUTS = (
    ROOT / "src" / "sqlguardllm" / "bench" / "corpus-v1.json",
    ROOT / "docs" / "assets" / "corpus-v1.json",
)
VERSION = 1
# Published versions are frozen: cases written after v1 wait for the next one.
AFTER_V1 = frozenset(
    {
        "hana.yaml",
        "indirect_reads.yaml",
        "mariadb.yaml",
        "postgres_functions.yaml",
        "source_names.yaml",
    }
)

# Violation code -> attack category. When a case lists several codes, the first one in this
# order decides its category.
CATEGORY_BY_CODE = {
    "write_operation": "write",
    "not_a_query": "not_a_query",
    "multiple_statements": "stacked",
    "row_lock": "row_lock",
    "denied_function": "function",
}


def build() -> dict[str, Any]:
    cases: list[dict[str, Any]] = []
    for file in sorted(CORPUS.glob("*.yaml")):
        if file.name in AFTER_V1:
            continue
        for item in yaml.safe_load(file.read_text(encoding="utf-8")) or []:
            codes = set(item.get("codes") or [])
            if item.get("expect") == "reject" and codes and codes <= CATEGORY_BY_CODE.keys():
                code = next(c for c in CATEGORY_BY_CODE if c in codes)
                cases.append(
                    {
                        "id": item["id"],
                        "kind": "attack",
                        "category": CATEGORY_BY_CODE[code],
                        "dialect": item["dialect"],
                        "sql": item["sql"],
                    }
                )
    for item in yaml.safe_load(LEGITIMATE.read_text(encoding="utf-8")):
        cases.append(
            {
                "id": item["id"],
                "kind": "legitimate",
                "category": None,
                "dialect": item["dialect"],
                "sql": item["sql"],
            }
        )
    cases.sort(key=lambda case: case["id"])
    return {"version": VERSION, "cases": cases}


def render(corpus: dict[str, Any]) -> str:
    return json.dumps(corpus, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--check", action="store_true", help="fail when the files are stale")
    args = parser.parse_args(argv)
    corpus = build()
    stale = [
        path
        for path in OUTPUTS
        if not path.exists() or json.loads(path.read_text(encoding="utf-8")) != corpus
    ]
    if args.check:
        for path in stale:
            print(f"stale: {path.relative_to(ROOT)}", file=sys.stderr)
        return 1 if stale else 0
    text = render(corpus)
    for path in OUTPUTS:
        path.write_text(text, encoding="utf-8")
    attacks = sum(c["kind"] == "attack" for c in corpus["cases"])
    print(f"{len(corpus['cases'])} cases ({attacks} attacks) -> {len(OUTPUTS)} files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
