"""``sqlguardllm diff``: what a policy change does to queries you wrote, case by case.

Experimental: not covered by the 1.x stability guarantee (see docs/STABILITY.md); it may
change in a minor release.

``shadow`` measures a candidate policy against private traffic and keeps no SQL. This is for
**authored fixtures** that are safe to show in a pull request: it runs every case under a base
and a candidate policy and reports the decision, the violation codes, the rewritten SQL, the
row filters, masks and limit, and the advice score before and after. It also compares the two
policies themselves, so a dropped row filter shows up even with no case that touches it.
``--fail-on`` turns the changes you care about into a non-zero exit code for CI.
"""

from __future__ import annotations

import difflib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlguardllm.audit import redact_sql
from sqlguardllm.classes import effective_columns
from sqlguardllm.guard import Guard
from sqlguardllm.policy import Policy, read_mapping
from sqlguardllm.policy_set import PolicySet
from sqlguardllm.result import PolicyError

REPORT_SCHEMA_VERSION = 1
GATES = (
    "newly-allowed",
    "newly-denied",
    "filter-removed",
    "mask-removed",
    "hidden-removed",
    "limit-raised",
    "any-change",
)
_CASE_FIELDS = {"name", "sql", "role", "context", "expect", "violation", "sql_contains"}
_IGNORED = {"expect", "violation", "sql_contains"}  # `sqlguardllm test` fields: not used here


class DiffError(Exception):
    """Invalid input to a diff run; the message is meant for the person running it."""


@dataclass(frozen=True)
class Case:
    name: str
    sql: str
    role: str | None = None
    context: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class Side:
    """What one policy does to one case."""

    decision: str  # "allow" or "deny"
    codes: tuple[str, ...] = ()
    sql: str | None = None
    row_filters: tuple[str, ...] = ()
    masked_columns: Mapping[str, str] = field(default_factory=dict)
    limit: int | None = None
    score: int | None = None


@dataclass(frozen=True)
class CaseDiff:
    case: Case
    base: Side
    candidate: Side
    changes: tuple[str, ...]


@dataclass(frozen=True)
class StaticChange:
    kind: str
    detail: str
    role: str | None = None


@dataclass(frozen=True)
class DiffReport:
    cases: tuple[CaseDiff, ...]
    static: tuple[StaticChange, ...]
    dialect: str = ""

    @property
    def changed(self) -> tuple[CaseDiff, ...]:
        return tuple(c for c in self.cases if c.changes)

    def tripped(self, gates: Sequence[str]) -> list[str]:
        """The gates in ``gates`` that this report trips."""
        kinds = {change for c in self.cases for change in c.changes}
        kinds |= {s.kind for s in self.static}
        found = [g for g in gates if g != "any-change" and g in kinds]
        if "any-change" in gates and (kinds or self.static):
            found.append("any-change")
        return found


# --- loading -----------------------------------------------------------------------------


def _case(value: object, index: int) -> Case:
    label = f"case {index}"
    if not isinstance(value, dict) or value.keys() - _CASE_FIELDS:
        raise DiffError(f"{label} must be an object with known fields")
    sql = value.get("sql")
    if not isinstance(sql, str) or not sql.strip():
        raise DiffError(f"{label} needs a non-blank sql string")
    role, context = value.get("role"), value.get("context")
    if role is not None and (not isinstance(role, str) or not role.strip()):
        raise DiffError(f"{label} role must be a non-blank string")
    if context is not None and not isinstance(context, dict):
        raise DiffError(f"{label} context must be an object")
    name = value.get("name", label)
    if not isinstance(name, str) or not name.strip():
        raise DiffError(f"{label} name must be a non-blank string")
    clean = "".join(ch if ch.isprintable() else " " for ch in name).strip() or label
    return Case(clean, sql, role, context)


def load_cases(path: Path) -> list[Case]:
    """Cases from a ``sqlguardllm test`` file, a ``.jsonl`` file or a ``.sql``/``.txt`` file."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise DiffError(f"cannot read the cases: {exc}") from exc
    suffix = path.suffix.lower()
    if suffix in (".yaml", ".yml", ".json"):
        try:
            data = read_mapping(path)
        except (PolicyError, ValueError, OSError) as exc:
            raise DiffError("invalid cases file") from exc
        values = data.get("cases")
        if not isinstance(values, list) or not values:
            raise DiffError("the cases file must contain a non-empty cases list")
        return [_case(value, i) for i, value in enumerate(values, 1)]
    cases: list[Case] = []
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("--"):
            continue
        if suffix == ".jsonl":
            try:
                cases.append(_case(json.loads(line), number))
            except json.JSONDecodeError as exc:
                raise DiffError(f"{path}:{number}: not a JSON object") from exc
        else:
            cases.append(Case(f"line {number}", line))
    if not cases:
        raise DiffError("the cases file has no queries")
    return cases


@dataclass(frozen=True)
class Source:
    """A policy file: one policy, or a policy set with roles."""

    policies: Mapping[str | None, Policy]
    guards: Mapping[str | None, Guard]

    @property
    def is_set(self) -> bool:
        return None not in self.policies


def load_source(path: Path, what: str) -> Source:
    try:
        data = read_mapping(path)
    except (OSError, PolicyError, ValueError) as exc:
        raise DiffError(f"cannot read the {what} policy: {type(exc).__name__}") from exc
    try:
        if "base" not in data and "roles" not in data:
            policy = Policy.from_dict(data)
            return Source({None: policy}, {None: Guard(policy)})
        policy_set = PolicySet.from_dict(data)
        policies: dict[str | None, Policy] = {r: policy_set.for_role(r) for r in policy_set.roles}
        guards: dict[str | None, Guard] = {r: policy_set.guard(r) for r in policy_set.roles}
        return Source(policies, guards)
    except (PolicyError, TypeError, ValueError) as exc:
        raise DiffError(f"invalid {what} policy: {exc}") from exc


# --- one case ----------------------------------------------------------------------------


def _side(guard: Guard, case: Case) -> Side:
    explanation = guard.explain(case.sql, case.context)
    result = guard.check(case.sql, case.context)
    return Side(
        decision="allow" if result.ok else "deny",
        codes=tuple(sorted(code.value for code in result.codes)),
        sql=result.sql,
        row_filters=tuple(sorted(explanation.row_filters)),
        masked_columns=dict(sorted(explanation.masked_columns.items())),
        limit=explanation.limit,
        score=explanation.advice.score if explanation.advice is not None else None,
    )


def _changes(base: Side, cand: Side) -> tuple[str, ...]:
    found: list[str] = []
    if base.decision != cand.decision:
        found.append("newly-allowed" if cand.decision == "allow" else "newly-denied")
    elif base.decision == "deny":
        if base.codes != cand.codes:
            found.append("codes-changed")
    else:
        if base.sql != cand.sql:
            found.append("rewritten")
        if set(base.row_filters) - set(cand.row_filters):
            found.append("filter-removed")
        if set(cand.row_filters) - set(base.row_filters):
            found.append("filter-added")
        if set(base.masked_columns) - set(cand.masked_columns):
            found.append("mask-removed")
        if set(cand.masked_columns) - set(base.masked_columns):
            found.append("mask-added")
        if base.limit != cand.limit:
            raised = cand.limit is None or (base.limit is not None and cand.limit > base.limit)
            found.append("limit-raised" if raised else "limit-lowered")
    if base.score != cand.score:
        found.append("score-changed")
    return tuple(found)


def _case_role(source: Source, case: Case, index: int, what: str) -> str | None:
    if not source.is_set:
        if case.role is not None:
            raise DiffError(f"case {index} names a role but the {what} policy is not a policy set")
        return None
    if case.role is None:
        raise DiffError(f"case {index} needs a role for the policy set")
    if case.role not in source.policies:
        raise DiffError(f"case {index} names a role the {what} policy set does not have")
    return case.role


# --- the policies themselves -------------------------------------------------------------


def _names(values: Any) -> set[str]:
    return {str(v).lower() for v in (values or ())}


def _static_one(base: Policy, cand: Policy, role: str | None) -> list[StaticChange]:
    out: list[StaticChange] = []

    def add(kind: str, detail: str) -> None:
        out.append(StaticChange(kind, detail, role))

    old_t, new_t = base.tables, cand.tables
    if old_t is not None and new_t is None:
        add("tables-widened", "every table is now allowed")
    elif old_t is None and new_t is not None:
        add("tables-narrowed", "tables are now limited to an allowlist")
    elif old_t is not None and new_t is not None:
        for name in sorted(_names(new_t) - _names(old_t)):
            add("table-added", name)
        for name in sorted(_names(old_t) - _names(new_t)):
            add("table-removed", name)

    old_h, old_m = effective_columns(base)
    new_h, new_m = effective_columns(cand)
    old_hidden, new_hidden = _names(old_h), _names(new_h)
    for name in sorted(old_hidden - new_hidden):
        add("hidden-removed", name)
    for name in sorted(new_hidden - old_hidden):
        add("hidden-added", name)
    old_masks = {k.lower(): v for k, v in old_m.items()}
    new_masks = {k.lower(): v for k, v in new_m.items()}
    for name in sorted(set(old_masks) - set(new_masks) - new_hidden):
        add("mask-removed", name)
    for name in sorted(set(new_masks) - set(old_masks)):
        add("mask-added", name)
    for name in sorted(set(old_masks) & set(new_masks)):
        if old_masks[name] != new_masks[name]:
            add("mask-changed", f"{name}: {old_masks[name]} -> {new_masks[name]}")

    old_f = {k.lower(): v for k, v in base.row_filters.items()}
    new_f = {k.lower(): v for k, v in cand.row_filters.items()}
    for name in sorted(set(old_f) - set(new_f)):
        add("filter-removed", f"{name}: {old_f[name]}")
    for name in sorted(set(new_f) - set(old_f)):
        add("filter-added", f"{name}: {new_f[name]}")
    for name in sorted(set(old_f) & set(new_f)):
        if old_f[name] != new_f[name]:
            add("filter-changed", f"{name}: {old_f[name]} -> {new_f[name]}")

    if base.max_rows != cand.max_rows:
        raised = cand.max_rows is None or (
            base.max_rows is not None and cand.max_rows > base.max_rows
        )
        add(
            "limit-raised" if raised else "limit-lowered",
            f"max_rows {base.max_rows} -> {cand.max_rows}",
        )

    old_c, new_c = Guard(base)._compiled, Guard(cand)._compiled
    for fn in sorted(old_c.denied - new_c.denied):
        add("function-allowed", fn)
    for fn in sorted(new_c.denied - old_c.denied):
        add("function-denied", fn)

    old_r = {k.lower(): _names(v) for k, v in base.required_filters.items()}
    new_r = {k.lower(): _names(v) for k, v in cand.required_filters.items()}
    for name in sorted(old_r):
        if name not in new_r:
            add("required-filter-removed", name)
        elif old_r[name] - new_r[name]:
            add(
                "required-filter-removed", f"{name}: {', '.join(sorted(old_r[name] - new_r[name]))}"
            )
    old_a = {k.lower(): v for k, v in base.aggregate_only.items()}
    new_a = {k.lower(): v for k, v in cand.aggregate_only.items()}
    for name, k in sorted(old_a.items()):
        if name not in new_a:
            add("aggregate-weakened", f"{name}: minimum group size {k} removed")
        elif new_a[name] < k:
            add("aggregate-weakened", f"{name}: minimum group size {k} -> {new_a[name]}")
    return out


def static_diff(base: Source, cand: Source) -> list[StaticChange]:
    if base.is_set != cand.is_set:
        raise DiffError("the base and the candidate must both be policies or both policy sets")
    if not base.is_set:
        return _static_one(base.policies[None], cand.policies[None], None)
    out: list[StaticChange] = []
    roles = {r for r in (*base.policies, *cand.policies) if r is not None}
    for role in sorted(roles):
        if role not in cand.policies:
            out.append(StaticChange("role-removed", role, role))
        elif role not in base.policies:
            out.append(StaticChange("role-added", role, role))
        else:
            out += _static_one(base.policies[role], cand.policies[role], role)
    return out


# --- running -----------------------------------------------------------------------------


def run_diff(base_file: Path, candidate_file: Path, cases_file: Path | None) -> DiffReport:
    base, cand = load_source(base_file, "base"), load_source(candidate_file, "candidate")
    static = static_diff(base, cand)
    cases = load_cases(cases_file) if cases_file is not None else []
    diffs: list[CaseDiff] = []
    for index, case in enumerate(cases, 1):
        role_b = _case_role(base, case, index, "base")
        role_c = _case_role(cand, case, index, "candidate")
        before = _side(base.guards[role_b], case)
        after = _side(cand.guards[role_c], case)
        diffs.append(CaseDiff(case, before, after, _changes(before, after)))
    first = next(iter(base.policies.values()))
    return DiffReport(tuple(diffs), tuple(static), first.dialect)


# --- output ------------------------------------------------------------------------------


def _shown(sql: str | None, dialect: str, redact: bool) -> str | None:
    """The SQL as printed: literals replaced when ``--redact``; hidden when it can't be."""
    if sql is None or not redact:
        return sql
    return redact_sql(sql, dialect) or "(could not be redacted)"


def _side_dict(side: Side, dialect: str, redact: bool) -> dict[str, Any]:
    return {
        "decision": side.decision,
        "codes": list(side.codes),
        "sql": _shown(side.sql, dialect, redact),
        "row_filters": list(side.row_filters),
        "masked_columns": dict(side.masked_columns),
        "limit": side.limit,
        "score": side.score,
    }


def _sql_diff(before: str | None, after: str | None) -> str:
    if before is None or after is None or before == after:
        return ""
    lines = difflib.unified_diff(
        [before], [after], fromfile="base", tofile="candidate", lineterm="", n=0
    )
    return "\n".join(lines)


def to_dict(
    report: DiffReport, *, redact: bool = False, gates: Sequence[str] = ()
) -> dict[str, Any]:
    dialect = report.dialect
    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "redacted": redact,
        "summary": {
            "cases": len(report.cases),
            "changed": len(report.changed),
            "static_changes": len(report.static),
        },
        "gates_tripped": report.tripped(gates),
        "static": [{"kind": s.kind, "detail": s.detail, "role": s.role} for s in report.static],
        "cases": [
            {
                "name": c.case.name,
                "role": c.case.role,
                "sql": _shown(c.case.sql, dialect, redact),
                "changes": list(c.changes),
                "base": _side_dict(c.base, dialect, redact),
                "candidate": _side_dict(c.candidate, dialect, redact),
                "sql_diff": _sql_diff(
                    _shown(c.base.sql, dialect, redact), _shown(c.candidate.sql, dialect, redact)
                ),
            }
            for c in report.cases
        ],
    }


def _fence(text: str, language: str = "") -> str:
    ticks = "```"
    while ticks in text:
        ticks += "`"
    return f"{ticks}{language}\n{text}\n{ticks}"


def render_text(data: dict[str, Any]) -> str:
    s = data["summary"]
    lines = [f"{s['changed']} of {s['cases']} cases changed, {s['static_changes']} policy changes"]
    for change in data["static"]:
        who = f"[{change['role']}] " if change["role"] else ""
        lines.append(f"  policy: {who}{change['kind']}: {change['detail']}")
    for case in data["cases"]:
        if not case["changes"]:
            continue
        lines.append(f"CHANGED {case['name']}: {', '.join(case['changes'])}")
        lines.append(
            f"  {case['base']['decision']} -> {case['candidate']['decision']}"
            f" ({', '.join(case['candidate']['codes']) or 'no violation'})"
        )
        if case["sql_diff"]:
            lines += [f"  {row}" for row in case["sql_diff"].splitlines()]
        elif "newly-allowed" in case["changes"] and case["candidate"]["sql"]:
            lines.append(f"  now runs: {case['candidate']['sql']}")
    if data["gates_tripped"]:
        lines.append("GATES TRIPPED: " + ", ".join(data["gates_tripped"]))
    return "\n".join(lines)


def render_markdown(data: dict[str, Any]) -> str:
    s = data["summary"]
    verdict = (
        "**Gates tripped: " + ", ".join(data["gates_tripped"]) + "**"
        if data["gates_tripped"]
        else "No gate tripped."
    )
    lines = [
        "## Policy diff",
        "",
        f"{s['changed']} of {s['cases']} cases changed; "
        f"{s['static_changes']} changes in the policy. {verdict}",
        "",
    ]
    if data["static"]:
        lines += ["### Policy changes", "", "| Role | Change | Detail |", "|---|---|---|"]
        for c in data["static"]:
            detail = c["detail"].replace("|", "\\|")
            lines.append(f"| {c['role'] or ''} | `{c['kind']}` | {detail} |")
        lines.append("")
    changed = [c for c in data["cases"] if c["changes"]]
    if changed:
        lines += ["### Cases that changed", ""]
    for case in changed:
        lines += [
            f"#### {case['name']}",
            "",
            f"`{'`, `'.join(case['changes'])}`: "
            f"{case['base']['decision']} → {case['candidate']['decision']}",
            "",
        ]
        if case["sql_diff"]:
            lines += [_fence(case["sql_diff"], "diff"), ""]
        elif "newly-allowed" in case["changes"] and case["candidate"]["sql"]:
            lines += ["Now runs:", "", _fence(case["candidate"]["sql"], "sql"), ""]
    return "\n".join(lines).rstrip() + "\n"
