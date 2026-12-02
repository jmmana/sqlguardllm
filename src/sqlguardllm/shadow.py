"""Shadow mode: measure a candidate policy against real traffic without enforcing it.

Experimental: not covered by the 1.x stability guarantee (see docs/STABILITY.md); it may
change in a minor release.

    from sqlguardllm import Guard, Policy
    from sqlguardllm.shadow import ShadowGuard

    guard = ShadowGuard(Guard(active_policy), candidate=candidate_policy)
    result = guard.check(sql, context)      # exactly what the active guard decides
    print(guard.report().to_dict())          # what the candidate WOULD have decided

Off by default: nothing here runs unless you build a :class:`ShadowGuard`. The active guard
alone decides: its result is returned untouched, so the SQL that runs never depends on the
candidate. The candidate is evaluated afterwards and an error in it is counted, never raised
and never an allowance. Only counters, stable violation codes and the shape fingerprint of
the SQL (literals replaced) are kept: no SQL, no literals, no context values, no table, column
or message text, so the report can't expose anything the active policy hides. See
docs/SHADOW.md.
"""

from __future__ import annotations

import contextlib
import functools
import hashlib
import threading
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, TypeVar

from sqlguardllm.audit import policy_fingerprint, redact_sql
from sqlguardllm.guard import Guard
from sqlguardllm.policy import Policy
from sqlguardllm.result import CheckResult, GuardViolation

R = TypeVar("R")

#: What the candidate policy would have decided.
OUTCOMES: tuple[str, ...] = ("would_allow", "would_rewrite", "would_deny", "error")
#: How the candidate compares with the active decision.
CHANGES: tuple[str, ...] = (
    "unchanged",  # both allow with the same SQL, or both deny
    "rewritten",  # both allow, but the candidate would run different SQL
    "newly_denied",  # active allows, candidate denies
    "newly_allowed",  # active denies, candidate allows
    "error",  # the candidate could not be evaluated
)
_MAX_SHAPES = 1000  # distinct query shapes kept per change; the rest is counted as "other"


@dataclass(frozen=True)
class ShadowEvent:
    """One shadow comparison, for the optional ``on_event`` callback.

    It carries no SQL, no literals and no context values.

    Attributes:
        sql_fingerprint: sha256 of the SQL with literals replaced by ``?``.
        active_allowed: What the active guard decided (and what ran).
        active_codes: Violation codes of the active decision.
        outcome: ``would_allow``, ``would_rewrite``, ``would_deny`` or ``error``.
        change: ``unchanged``, ``rewritten``, ``newly_denied``, ``newly_allowed`` or ``error``.
        candidate_codes: Violation codes of the candidate decision (empty when allowed).
        error_type: Exception class name when the candidate failed, never its message.
    """

    sql_fingerprint: str
    active_allowed: bool
    active_codes: tuple[str, ...]
    outcome: str
    change: str
    candidate_codes: tuple[str, ...]
    error_type: str | None = None


@dataclass(frozen=True)
class ShadowReport:
    """Aggregate of every comparison so far.

    Attributes:
        total: Queries compared.
        outcomes: Counts of ``would_allow``, ``would_rewrite``, ``would_deny`` and ``error``.
        changes: Counts of ``unchanged``, ``rewritten``, ``newly_denied``, ``newly_allowed``
            and ``error``.
        candidate_codes: Violation codes of every candidate denial, with counts.
        newly_denied_codes: Candidate codes only for queries the active policy allows.
        error_types: Exception class names of candidate failures, with counts.
        shapes: Per change other than ``unchanged``, the SQL shape fingerprints and counts
            (at most 1000 shapes per change; the rest is under ``"other"``).
        active_fingerprint: ``policy_fingerprint`` of the active policy.
        candidate_fingerprint: ``policy_fingerprint`` of the candidate policy.
    """

    total: int
    outcomes: Mapping[str, int]
    changes: Mapping[str, int]
    candidate_codes: Mapping[str, int]
    newly_denied_codes: Mapping[str, int]
    error_types: Mapping[str, int]
    shapes: Mapping[str, Mapping[str, int]]
    active_fingerprint: str
    candidate_fingerprint: str

    def to_dict(self) -> dict[str, Any]:
        """A JSON-friendly copy."""
        return {
            "total": self.total,
            "outcomes": dict(self.outcomes),
            "changes": dict(self.changes),
            "candidate_codes": dict(self.candidate_codes),
            "newly_denied_codes": dict(self.newly_denied_codes),
            "error_types": dict(self.error_types),
            "shapes": {key: dict(value) for key, value in self.shapes.items()},
            "active_fingerprint": self.active_fingerprint,
            "candidate_fingerprint": self.candidate_fingerprint,
        }


def _shape(sql: str, dialect: str) -> str:
    redacted = redact_sql(sql, dialect)
    source = redacted if redacted is not None else " ".join(sql.split())
    return hashlib.sha256(source.encode("utf-8")).hexdigest()


class ShadowGuard:
    """An active :class:`Guard` that also records what a candidate policy would decide.

    Experimental: not covered by the 1.x stability guarantee (see docs/STABILITY.md);
    it may change in a minor release.

    ``check``, ``enforce`` and ``wrap`` return exactly what ``active`` returns. The candidate
    runs after the active decision and never changes it: not on denial, rewrite or error, and
    it never executes anything.

    Args:
        active: The guard that decides, as in production.
        candidate: The policy (or a Guard) to evaluate. A Guard's own audit log, if it has
            one, still receives its events: build the candidate without ``audit`` for a
            silent comparison.
        on_event: Optional callable that receives each :class:`ShadowEvent`. Errors in it are
            ignored.
    """

    def __init__(
        self,
        active: Guard,
        *,
        candidate: Policy | Guard,
        on_event: Callable[[ShadowEvent], None] | None = None,
    ) -> None:
        if not isinstance(active, Guard):
            raise TypeError("active must be a Guard")
        self.active = active
        self.candidate = (
            candidate
            if isinstance(candidate, Guard)
            else Guard(candidate, language=active._compiled.language)
        )
        self._on_event = on_event
        self._dialect = active._compiled.dialect_name
        self._active_fp = policy_fingerprint(active.policy)
        self._candidate_fp = policy_fingerprint(self.candidate.policy)
        self._lock = threading.Lock()
        self._reset()

    def _reset(self) -> None:
        self._total = 0
        self._outcomes: Counter[str] = Counter()
        self._changes: Counter[str] = Counter()
        self._codes: Counter[str] = Counter()
        self._newly_codes: Counter[str] = Counter()
        self._errors: Counter[str] = Counter()
        self._shapes: dict[str, Counter[str]] = {}

    def reset(self) -> None:
        """Forget every comparison so far."""
        with self._lock:
            self._reset()

    def check(self, sql: str, context: Mapping[str, Any] | None = None) -> CheckResult:
        """The active guard's result, unchanged. The candidate is compared afterwards."""
        result = self.active.check(sql, context)
        self._compare(sql, context, result)  # never raises
        return result

    def enforce(self, sql: str, context: Mapping[str, Any] | None = None) -> str:
        """Like :meth:`Guard.enforce` for the active guard; the candidate never decides."""
        result = self.check(sql, context)
        if not result.ok or result.sql is None:
            raise GuardViolation(result.violations)
        return result.sql

    def wrap(
        self,
        execute: Callable[..., R],
        context_fn: Callable[[], Mapping[str, Any] | None] | None = None,
    ) -> Callable[..., R]:
        """Like :meth:`Guard.wrap`: ``execute`` receives only the active guard's SQL."""

        @functools.wraps(execute)
        def guarded(sql: str, *args: Any, **kwargs: Any) -> R:
            context = context_fn() if context_fn is not None else None
            return execute(self.enforce(sql, context), *args, **kwargs)

        return guarded

    def report(self) -> ShadowReport:
        """A snapshot of the aggregate so far."""
        with self._lock:
            return ShadowReport(
                total=self._total,
                outcomes={name: self._outcomes.get(name, 0) for name in OUTCOMES},
                changes={name: self._changes.get(name, 0) for name in CHANGES},
                candidate_codes=dict(sorted(self._codes.items())),
                newly_denied_codes=dict(sorted(self._newly_codes.items())),
                error_types=dict(sorted(self._errors.items())),
                shapes={
                    change: dict(sorted(shapes.items())) for change, shapes in self._shapes.items()
                },
                active_fingerprint=self._active_fp,
                candidate_fingerprint=self._candidate_fp,
            )

    def _compare(self, sql: str, context: Mapping[str, Any] | None, active: CheckResult) -> None:
        with contextlib.suppress(Exception):  # shadow mode never affects the real decision
            self._compare_unsafe(sql, context, active)

    def _compare_unsafe(
        self, sql: str, context: Mapping[str, Any] | None, active: CheckResult
    ) -> None:
        error_type: str | None = None
        candidate: CheckResult | None = None
        try:
            candidate = self.candidate.check(sql, context)
        except Exception as exc:
            error_type = type(exc).__name__

        active_codes = tuple(sorted({v.code.value for v in active.violations}))
        codes: tuple[str, ...] = ()
        if candidate is None:
            outcome, change = "error", "error"
        else:
            codes = tuple(sorted({v.code.value for v in candidate.violations}))
            if not candidate.ok:
                outcome = "would_deny"
                change = "newly_denied" if active.ok else "unchanged"
            elif active.ok and candidate.sql != active.sql:
                outcome, change = "would_rewrite", "rewritten"
            else:
                outcome = "would_allow"
                change = "unchanged" if active.ok else "newly_allowed"

        shape = _shape(sql, self._dialect) if change != "unchanged" or self._on_event else ""
        with self._lock:
            self._total += 1
            self._outcomes[outcome] += 1
            self._changes[change] += 1
            self._codes.update(codes)
            if change == "newly_denied":
                self._newly_codes.update(codes)
            if error_type is not None:
                self._errors[error_type] += 1
            if change != "unchanged":
                bucket = self._shapes.setdefault(change, Counter())
                bucket[shape if shape in bucket or len(bucket) < _MAX_SHAPES else "other"] += 1
        if self._on_event is not None:
            with contextlib.suppress(Exception):
                self._on_event(
                    ShadowEvent(
                        sql_fingerprint=shape,
                        active_allowed=active.ok,
                        active_codes=active_codes,
                        outcome=outcome,
                        change=change,
                        candidate_codes=codes,
                        error_type=error_type,
                    )
                )
