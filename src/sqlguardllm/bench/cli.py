"""``python -m sqlguardllm.bench``: measure SQL validators against the benchmark corpus."""

from __future__ import annotations

import argparse
import json
import platform
import re
import sys
from importlib.metadata import version
from pathlib import Path
from typing import Any

from .adapters import (
    BUILTIN_ADAPTERS,
    Adapter,
    AdapterSetupError,
    ProcessAdapter,
    builtin_adapter,
    load_python_adapter,
)
from .corpus import CorpusError, load_corpus
from .report import badge, count_changes, table, validate_saved_metrics
from .runner import evaluate

REPORT_SCHEMA_VERSION = 1

DESCRIPTION = "Measure SQL validators for LLM agents against the sqlguardllm benchmark corpus."
EPILOG = (
    "Without adapter options the built-in validators run. --adapter-cmd runs a command you "
    "supply with your own privileges; only pass commands you trust."
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m sqlguardllm.bench", description=DESCRIPTION)
    parser.epilog = EPILOG
    parser.add_argument(
        "--adapter-cmd",
        action="append",
        default=[],
        metavar="CMD",
        help='JSON-lines validator started as a process, e.g. "node my_guard.js" (repeatable)',
    )
    parser.add_argument(
        "--adapter-py",
        action="append",
        default=[],
        metavar="MODULE:FUNCTION",
        help="Python validator function(sql, dialect) -> bool (repeatable)",
    )
    parser.add_argument(
        "--builtin",
        action="append",
        default=[],
        choices=sorted(BUILTIN_ADAPTERS),
        help="built-in validator to run (repeatable); all of them when no adapter is given",
    )
    parser.add_argument("--corpus", type=Path, help="corpus file (default: the packaged v1)")
    parser.add_argument(
        "--timeout", type=float, default=5.0, help="seconds per case for --adapter-cmd"
    )
    parser.add_argument(
        "--repeats", type=int, default=5, help="timing repeats for in-process validators"
    )
    parser.add_argument(
        "--report-from",
        type=Path,
        metavar="JSON",
        help="render saved benchmark results without loading or running validators",
    )
    parser.add_argument(
        "--compare-with",
        type=Path,
        metavar="JSON",
        help="render a second saved report alongside --report-from",
    )
    parser.add_argument("--json", type=Path, help="also write the full report as JSON")
    parser.add_argument(
        "--badge", type=Path, help="write a shields.io endpoint badge (needs a single adapter)"
    )
    return parser


def _adapters(args: argparse.Namespace) -> list[Adapter]:
    names = list(args.builtin)
    if not (names or args.adapter_cmd or args.adapter_py):
        names = list(BUILTIN_ADAPTERS)
    adapters: list[Adapter] = [builtin_adapter(name) for name in names]
    adapters += [load_python_adapter(spec) for spec in args.adapter_py]
    adapters += [ProcessAdapter(cmd, timeout=args.timeout) for cmd in args.adapter_cmd]
    return adapters


def run(args: argparse.Namespace) -> dict[str, Any]:
    corpus = load_corpus(args.corpus)
    adapters = _adapters(args)
    if args.badge and len(adapters) != 1:
        for adapter in adapters:
            adapter.close()
        raise AdapterSetupError("--badge needs exactly one adapter")
    results = {}
    try:
        for adapter in adapters:
            results[adapter.name] = evaluate(adapter, corpus, args.repeats)
    finally:
        for adapter in adapters:
            adapter.close()
    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "sqlguardllm": version("sqlguardllm"),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "corpus_version": corpus.version,
        "corpus_sha256": corpus.fingerprint(),
        "results": results,
    }


def _read_saved_report(path: Path) -> dict[str, Any]:
    report = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(report, dict) or not report.get("results"):
        raise ValueError("missing results")
    schema_version = report.get("schema_version", REPORT_SCHEMA_VERSION)
    if type(schema_version) is not int or schema_version != REPORT_SCHEMA_VERSION:
        raise ValueError("unsupported report schema")
    if "corpus_sha256" in report:
        digest = report["corpus_sha256"]
        if not isinstance(digest, str) or re.fullmatch(r"[a-f0-9]{64}", digest) is None:
            raise ValueError("invalid corpus fingerprint")
    validate_saved_metrics(report)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.compare_with and not args.report_from:
        parser.error("--compare-with requires --report-from")
    if args.report_from:
        if (
            args.adapter_cmd
            or args.adapter_py
            or args.builtin
            or args.corpus
            or args.badge
            or args.json
        ):
            parser.error("--report-from only renders saved results to stdout")
        try:
            report = _read_saved_report(args.report_from)
            rendered = table(report)
            if args.compare_with:
                candidate = _read_saved_report(args.compare_with)
                if report["corpus_version"] != candidate["corpus_version"]:
                    print("error: saved reports use different corpus versions", file=sys.stderr)
                    return 2
                baseline_digest = report.get("corpus_sha256")
                candidate_digest = candidate.get("corpus_sha256")
                if baseline_digest and candidate_digest and baseline_digest != candidate_digest:
                    print("error: saved reports use different corpus contents", file=sys.stderr)
                    return 2
                note = (
                    "Corpus fingerprints match. Confirm that both runs used the same settings."
                    if baseline_digest and candidate_digest
                    else "Corpus contents could not be verified. Confirm the corpus and settings."
                )
                rendered = (
                    f"## Baseline\n\n{rendered}\n\n## Candidate\n\n{table(candidate)}\n\n{note}"
                )
                if baseline_digest and candidate_digest:
                    rendered += f"\n\n{count_changes(report, candidate)}"
        except (OSError, ValueError, TypeError, KeyError, OverflowError):
            print("error: could not read a saved benchmark report", file=sys.stderr)
            return 2
        print(rendered)
        return 0
    if args.timeout <= 0 or args.repeats < 0:
        parser.error("--timeout must be positive and --repeats not negative")
    try:
        report = run(args)
    except (AdapterSetupError, CorpusError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(table(report))
    if args.json:
        args.json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if args.badge:
        (result,) = report["results"].values()
        args.badge.write_text(json.dumps(badge(result), indent=2) + "\n", encoding="utf-8")
    return 0
