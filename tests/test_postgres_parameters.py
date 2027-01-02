"""PostgreSQL parameters come back as they were written, and never open a hidden column."""

from __future__ import annotations

import pytest
import sqlglot

from sqlguardllm import Guard, Policy

AT_IS_A_COLUMN = sqlglot.parse_one("SELECT @a", dialect="postgres").find(sqlglot.exp.Abs)


def _guard(**policy: object) -> Guard:
    return Guard(Policy.from_dict({"dialect": "postgres", "tables": ["t"], **policy}))


@pytest.mark.parametrize("value", [":id", "%(id)s", "%s", "$1", "ABS(x)", "ABS(-5)"])
def test_the_parameter_is_kept(value: str) -> None:
    result = _guard().check(f"SELECT id FROM t WHERE id = {value}")
    assert result.ok and result.sql == f"SELECT id FROM t WHERE id = {value} LIMIT 1000"


@pytest.mark.skipif(AT_IS_A_COLUMN is None, reason="this sqlglot reads @a as a parameter")
@pytest.mark.parametrize("value", ["@p0", "@p0 + 1", "ABS(@p0)", "@p0 + @p1", "@p0 AND x = @p1"])
def test_the_parameter_of_npgsql_is_kept(value: str) -> None:
    result = _guard().check(f"/* é */ SELECT id FROM t WHERE id = {value}")
    assert result.ok and result.sql and result.sql.endswith(f"WHERE id = {value} LIMIT 1000")


def test_at_does_not_read_a_hidden_column() -> None:
    """``@salary`` is the absolute value of ``salary`` if nobody passes a parameter."""
    result = _guard(hidden_columns=["t.salary"]).check("SELECT @salary AS s FROM t")
    assert not result.ok or "@" not in (result.sql or "")


def test_a_masked_column_keeps_its_mask() -> None:
    result = _guard(masked_columns={"t.salary": "null"}).check("SELECT @salary AS s FROM t")
    assert not result.ok or "@" not in (result.sql or "")
