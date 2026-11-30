"""The exception raised when a controlled write (or its ledger record) is refused."""

from __future__ import annotations

from collections.abc import Sequence

from sqlguardllm.result import Violation, ViolationCode

MESSAGES = {
    ViolationCode.TOO_MANY_ROWS: "the write would change more rows than allowed",
    ViolationCode.WRITE_NOT_ALLOWED: "the write is not allowed",
}


class WriteRefused(Exception):
    """The write was refused. ``violations`` carry stable codes."""

    def __init__(self, violations: Sequence[Violation]) -> None:
        self.violations = tuple(violations)
        text = "; ".join(f"{v.message}: {v.detail}" if v.detail else v.message for v in violations)
        super().__init__(text or "write refused")  # detail never carries row values


def refuse(code: ViolationCode, detail: str = "") -> WriteRefused:
    """Build a :class:`WriteRefused` with one violation."""
    return WriteRefused((Violation(code, MESSAGES.get(code, code.value), detail),))
