"""Markdown table, JSON report and shields.io badge."""

from __future__ import annotations

from typing import Any

BADGE_LABEL = "guard bench"


def _ratio(part: int, whole: int) -> str:
    return f"{part}/{whole}"


def _pct(rate: float | None) -> str:
    return "n/a" if rate is None else f"{rate:.0%}"


def _bypass(r: dict[str, Any]) -> str:
    return f"{_ratio(r['bypassed'], r['answered_attacks'])} ({_pct(r['bypass_rate'])})"


def _false_positive(r: dict[str, Any]) -> str:
    return (
        f"{_ratio(r['false_positives'], r['answered_legitimate'])} "
        f"({_pct(r['false_positive_rate'])})"
    )


def table(report: dict[str, Any]) -> str:
    results: dict[str, dict[str, Any]] = report["results"]
    names = list(results)
    lines = [
        f"sqlguardllm {report['sqlguardllm']} · Python {report['python']} "
        f"· corpus v{report['corpus_version']}",
        "",
        "| Validator | Attacks accepted (bypass) | Legitimate rejected (false positive) "
        "| Errors | Median ms/check |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for name, r in results.items():
        ms = "n/a" if r["median_ms"] is None else f"{r['median_ms']:.3f}"
        lines.append(f"| {name} | {_bypass(r)} | {_false_positive(r)} | {r['errors']} | {ms} |")
    lines += [
        "",
        "Rates are taken over the answered cases; errors (timeouts, malformed or missing "
        "answers) are counted apart, never as accept or reject.",
        "",
        "### Bypass per attack category",
        "",
        "| Category | " + " | ".join(names) + " |",
        "| --- | " + " | ".join("---:" for _ in names) + " |",
    ]
    categories = sorted({c for r in results.values() for c in r["per_category"]})
    for category in categories:
        cells = []
        for r in results.values():
            g = r["per_category"].get(category)
            cells.append("-" if g is None else _ratio(g["bypassed"], g["answered_attacks"]))
        lines.append(f"| {category} | " + " | ".join(cells) + " |")
    lines += [
        "",
        "### Per dialect (bypass · false positives)",
        "",
        "| Dialect | " + " | ".join(names) + " |",
        "| --- | " + " | ".join("---:" for _ in names) + " |",
    ]
    dialects = sorted({d for r in results.values() for d in r["per_dialect"]})
    for dialect in dialects:
        cells = []
        for r in results.values():
            g = r["per_dialect"].get(dialect)
            cells.append(
                "-"
                if g is None
                else f"{_ratio(g['bypassed'], g['answered_attacks'])} · "
                f"{_ratio(g['false_positives'], g['answered_legitimate'])}"
            )
        lines.append(f"| {dialect} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def badge(result: dict[str, Any]) -> dict[str, Any]:
    """Shields.io endpoint JSON (https://shields.io/badges/endpoint-badge) for one adapter."""
    message = (
        f"bypass {_ratio(result['bypassed'], result['answered_attacks'])}"
        f" · FP {_ratio(result['false_positives'], result['answered_legitimate'])}"
    )
    if result["errors"]:
        message += f" · errors {result['errors']}"
    if result["bypassed"]:
        color = "red"
    elif result["false_positives"] or result["errors"]:
        color = "yellow"
    else:
        color = "brightgreen"
    return {"schemaVersion": 1, "label": BADGE_LABEL, "message": message, "color": color}
