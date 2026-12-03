"""Markdown table, JSON report and shields.io badge."""

from __future__ import annotations

from math import isclose, isfinite
from typing import Any

BADGE_LABEL = "guard bench"


def _count(group: dict[str, Any], field: str) -> int:
    value = group[field]
    if type(value) is not int or value < 0:
        raise ValueError("invalid benchmark count")
    return value


def _validate_counts(
    group: dict[str, Any], *, require_rates: bool, bypass_only: bool = False
) -> None:
    fields = [("bypassed", "answered_attacks", "bypass_rate")]
    if not bypass_only:
        fields.append(("false_positives", "answered_legitimate", "false_positive_rate"))
    for numerator, denominator, rate_key in fields:
        part, whole = _count(group, numerator), _count(group, denominator)
        if part > whole:
            raise ValueError("benchmark numerator exceeds answered cases")
        if require_rates or rate_key in group:
            rate = group[rate_key]
            if whole == 0 and rate is None:
                continue
            if (
                whole == 0
                or type(rate) not in (int, float)
                or not 0 <= rate <= 1
                or not isclose(rate, part / whole, abs_tol=1e-9)
            ):
                raise ValueError("inconsistent benchmark rate")


def validate_saved_metrics(report: dict[str, Any]) -> None:
    """Validate the values that will be used by the saved-report renderer."""
    results = report["results"]
    if not isinstance(results, dict) or not results:
        raise ValueError("invalid benchmark results")
    for result in results.values():
        if not isinstance(result, dict):
            raise ValueError("invalid benchmark result")
        _validate_counts(result, require_rates=True)
        _count(result, "errors")
        median = result["median_ms"]
        if median is not None and (
            type(median) not in (int, float) or median < 0 or not isfinite(median)
        ):
            raise ValueError("invalid benchmark timing")
        for field in ("per_category", "per_dialect"):
            groups = result[field]
            if not isinstance(groups, dict):
                raise ValueError("invalid benchmark groups")
            for group in groups.values():
                if not isinstance(group, dict):
                    raise ValueError("invalid benchmark group")
                _validate_counts(group, require_rates=False, bypass_only=(field == "per_category"))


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


def count_changes(baseline: dict[str, Any], candidate: dict[str, Any]) -> str:
    """Compare aggregate counts for validators present in both saved reports."""
    before, after = baseline["results"], candidate["results"]
    common = sorted(before.keys() & after.keys())
    if not common:
        return "No validator name is shared by both reports, so count changes are unavailable."

    counts = (
        "bypassed",
        "answered_attacks",
        "false_positives",
        "answered_legitimate",
        "errors",
    )
    lines = [
        "### Count changes (candidate minus baseline)",
        "",
        "| Validator | Attacks accepted | Attacks answered | Legitimate rejected "
        "| Legitimate answered | Errors |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name in common:
        changes = [after[name][field] - before[name][field] for field in counts]
        values = " | ".join(f"{change:+d}" if change else "0" for change in changes)
        label = " ".join(name.splitlines()).replace("|", r"\|")
        lines.append(f"| {label} | {values} |")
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
