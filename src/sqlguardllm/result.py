"""Results, violation codes and errors of sqlguardllm."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class ViolationCode(str, Enum):
    """Reasons why a query is rejected. Stable codes never change within a major version.

    The codes of experimental features (tainted sessions, controlled writes, stored procedures)
    are listed in ``EXPERIMENTAL_CODES`` and are not covered by the 1.x stability guarantee (see
    docs/STABILITY.md); every other code is stable.
    """

    PARSE_ERROR = "parse_error"
    EMPTY_STATEMENT = "empty_statement"
    MULTIPLE_STATEMENTS = "multiple_statements"
    NOT_A_QUERY = "not_a_query"
    WRITE_OPERATION = "write_operation"
    ROW_LOCK = "row_lock"
    TABLE_NOT_ALLOWED = "table_not_allowed"
    HIDDEN_COLUMN = "hidden_column"
    DENIED_FUNCTION = "denied_function"
    MISSING_CONTEXT = "missing_context"
    INVALID_CONTEXT = "invalid_context"
    TOO_COMPLEX = "too_complex"
    MISSING_REQUIRED_FILTER = "missing_required_filter"
    AGGREGATE_REQUIRED = "aggregate_required"
    AUDIT_FAILURE = "audit_failure"
    TAINTED_SESSION = "tainted_session"
    WRITE_NOT_ALLOWED = "write_not_allowed"
    WRITE_COLUMN_NOT_ALLOWED = "write_column_not_allowed"
    MISSING_WHERE = "missing_where"
    TOO_MANY_ROWS = "too_many_rows"
    PROCEDURE_NOT_ALLOWED = "procedure_not_allowed"
    PROCEDURE_PARAM_INVALID = "procedure_param_invalid"
    LOW_QUERY_SCORE = "low_query_score"
    SENSITIVE_LITERAL = "sensitive_literal"


#: Codes emitted only by experimental features. Not covered by the 1.x stability guarantee.
EXPERIMENTAL_CODES: frozenset[ViolationCode] = frozenset(
    {
        ViolationCode.TAINTED_SESSION,
        ViolationCode.WRITE_NOT_ALLOWED,
        ViolationCode.WRITE_COLUMN_NOT_ALLOWED,
        ViolationCode.MISSING_WHERE,
        ViolationCode.TOO_MANY_ROWS,
        ViolationCode.PROCEDURE_NOT_ALLOWED,
        ViolationCode.PROCEDURE_PARAM_INVALID,
        ViolationCode.LOW_QUERY_SCORE,
        ViolationCode.SENSITIVE_LITERAL,
    }
)


@dataclass(frozen=True)
class Violation:
    """One reason a query was rejected.

    Attributes:
        code: Stable machine-readable reason.
        message: Human-readable explanation, safe to show to a model or a user.
        detail: The offending SQL fragment or name, when there is one.
        fix: Optional remediation guidance, independent of SQL and caller context.
    """

    code: ViolationCode
    message: str
    detail: str = ""
    fix: str | None = field(default=None, repr=False, compare=False, kw_only=True)


def violation_to_dict(item: Violation) -> dict[str, str]:
    """Serialize optional guidance without changing older response fields."""
    data = {"code": item.code.value, "message": item.message, "detail": item.detail}
    if item.fix is not None:
        data["fix"] = item.fix
    return data


@dataclass(frozen=True)
class CheckResult:
    """Outcome of :meth:`sqlguardllm.Guard.check`.

    Attributes:
        ok: True when the query may run.
        sql: The rewritten SQL to execute (only when ``ok``).
        tables: Physical tables the query reads, as normalized dotted names.
        applied_filters: Row filters injected, one entry per filtered table occurrence.
        violations: Every reason the query was rejected (empty when ``ok``).
    """

    ok: bool
    sql: str | None = None
    tables: frozenset[str] = frozenset()
    applied_filters: tuple[str, ...] = ()
    violations: tuple[Violation, ...] = field(default_factory=tuple)

    @property
    def codes(self) -> frozenset[ViolationCode]:
        """The set of violation codes, handy for assertions and branching."""
        return frozenset(v.code for v in self.violations)

    @property
    def messages(self) -> list[str]:
        """Human-readable messages of every violation."""
        return [v.message for v in self.violations]


@dataclass(frozen=True)
class WriteCheckResult:
    """Outcome of :meth:`sqlguardllm.Guard.check_write`.

    Experimental: not covered by the 1.x stability guarantee (see docs/STABILITY.md);
    it may change in a minor release.

    Attributes:
        ok: True when the write may be previewed and, after approval, applied.
        sql: The rewritten write, with the row filters applied (only when ``ok``).
        operation: ``"insert"``, ``"update"`` or ``"delete"`` when the statement was recognized.
        table: The normalized target table, when it was resolved.
        max_rows: Most rows the write may change (the write policy's ``max_rows``).
        applied_filters: Row filters enforced on the write.
        violations: Every reason the write was rejected (empty when ``ok``).
        row_cap_enforced: Always ``False``: the rows an ``UPDATE`` or ``DELETE`` changes are only
            known by running it, so ``ok`` is not safe to execute without a row-count check (run it
            in a transaction and compare the affected rows with ``max_rows``).
    """

    ok: bool
    sql: str | None = None
    operation: str | None = None
    table: str | None = None
    max_rows: int | None = None
    applied_filters: tuple[str, ...] = ()
    violations: tuple[Violation, ...] = field(default_factory=tuple)
    row_cap_enforced: bool = False

    @property
    def codes(self) -> frozenset[ViolationCode]:
        """The set of violation codes, handy for assertions and branching."""
        return frozenset(v.code for v in self.violations)

    @property
    def messages(self) -> list[str]:
        """Human-readable messages of every violation."""
        return [v.message for v in self.violations]


class PolicyError(ValueError):
    """The policy itself is invalid. Raised when a :class:`~sqlguardllm.Guard` is created."""


class GuardViolation(Exception):
    """Raised by :meth:`sqlguardllm.Guard.enforce` when a query is rejected."""

    def __init__(self, violations: tuple[Violation, ...]) -> None:
        self.violations = violations
        super().__init__("; ".join(v.message for v in violations))
