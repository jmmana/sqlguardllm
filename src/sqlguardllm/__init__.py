"""sqlguardllm: the SQL firewall for LLM apps.

Validate SQL written by an untrusted source and rewrite it so it is a single read-only query
over allowlisted tables and columns, filtered per user and bounded in rows::

    from sqlguardllm import Guard, Policy

    guard = Guard(Policy(dialect="postgres", tables={"invoices"}, max_rows=1000))
    result = guard.check("SELECT * FROM invoices")
"""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version

from sqlguardllm.audit import AuditEvent, AuditLog
from sqlguardllm.explain import Explanation
from sqlguardllm.guard import Guard
from sqlguardllm.policy import FunctionPolicy, Policy, TableWrites, WritePolicy
from sqlguardllm.policy_set import PolicySet
from sqlguardllm.result import (
    CheckResult,
    GuardViolation,
    PolicyError,
    Violation,
    ViolationCode,
    WriteCheckResult,
)

try:
    __version__ = version("sqlguardllm")
except PackageNotFoundError:  # pragma: no cover - running from a source tree without install
    __version__ = "0.0.0"

# Public package exports. Keep the list in sync with docs/api.md.
__all__ = [
    "AuditEvent",
    "AuditLog",
    "CheckResult",
    "Explanation",
    "FunctionPolicy",
    "Guard",
    "GuardViolation",
    "Policy",
    "PolicyError",
    "PolicySet",
    "TableWrites",
    "Violation",
    "ViolationCode",
    "WriteCheckResult",
    "WritePolicy",
    "__version__",
]
