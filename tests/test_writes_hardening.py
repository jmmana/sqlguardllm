"""Hardening of Guard.check_write(): whole-row refs, filter columns, audit, row cap, duplicates."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest
import sqlglot
from sqlglot import exp

from sqlguardllm import Guard, Policy, PolicyError, ViolationCode
from sqlguardllm.result import WriteCheckResult

CONTEXT = {"user": {"tenant_id": 7}}
DIALECTS = ["postgres", "tsql"]


def make_guard(dialect: str, **overrides: Any) -> Guard:
    writes: dict[str, Any] = {
        "tables": {
            "orders": {"update": ["status", "notes"], "insert": True, "delete": True},
        },
        "max_rows": 50,
        "require_where": True,
    }
    writes.update(overrides.pop("writes", {}))
    audit = overrides.pop("audit", None)
    values: dict[str, Any] = {
        "dialect": dialect,
        "tables": {"orders", "customers"},
        "hidden_columns": {"orders.secret"},
        "row_filters": {"orders": "tenant_id = {user.tenant_id}"},
        "writes": writes,
    }
    values.update(overrides)
    return Guard(Policy(**values), audit=audit)


def details(result: WriteCheckResult) -> list[str]:
    return [v.detail for v in result.violations]


@pytest.mark.parametrize("dialect", DIALECTS)
def test_baseline_update_is_ok_and_row_cap_is_not_enforced(dialect: str) -> None:
    result = make_guard(dialect).check_write(
        "UPDATE orders SET status = 'x' WHERE id = 42", CONTEXT
    )
    assert result.ok, result.messages
    assert result.row_cap_enforced is False
    rejected = make_guard(dialect).check_write("DROP TABLE orders", CONTEXT)
    assert not rejected.ok
    assert rejected.row_cap_enforced is False


# --- 1: whole-row references -------------------------------------------------------------


@pytest.mark.parametrize(
    ("dialect", "sql"),
    [
        ("postgres", "UPDATE orders SET status = 'x' WHERE id = 1 AND orders::text LIKE '%tok%'"),
        (
            "postgres",
            "UPDATE orders SET status = 'x' WHERE id = 1 AND to_jsonb(orders) ->> 'secret' = 'a'",
        ),
        (
            "postgres",
            "UPDATE orders AS o SET status = 'x' WHERE id = 1 AND o::text LIKE '%a%'",
        ),
        ("postgres", "DELETE FROM orders WHERE id = 1 AND orders::text LIKE '%a%'"),
        (
            "tsql",
            "UPDATE orders SET status = 'x' WHERE id = 1 AND CAST(orders AS varchar(10)) = 'a'",
        ),
    ],
)
def test_whole_row_references_are_rejected(dialect: str, sql: str) -> None:
    result = make_guard(dialect).check_write(sql, CONTEXT)
    assert not result.ok
    assert ViolationCode.WRITE_NOT_ALLOWED in result.codes
    assert any("whole-row reference to orders" in d for d in details(result)), details(result)


def test_field_access_on_a_whole_row_is_rejected() -> None:
    result = make_guard("postgres").check_write(
        "UPDATE orders SET status = 'x' WHERE id = 1 AND (orders).secret = 'a'", CONTEXT
    )
    assert not result.ok
    assert ViolationCode.WRITE_NOT_ALLOWED in result.codes
    assert any("whole-row" in d or "field access" in d for d in details(result)), details(result)


@pytest.mark.parametrize("dialect", DIALECTS)
def test_any_other_table_node_is_rejected(dialect: str, monkeypatch: pytest.MonkeyPatch) -> None:
    real = sqlglot.parse

    def fake(sql: str, read: Any = None, **kwargs: Any) -> Any:
        trees = real(sql, read=read)
        where = trees[0].args["where"]
        extra = exp.In(
            this=exp.column("id"), expressions=[exp.Table(this=exp.to_identifier("customers"))]
        )
        where.set("this", exp.And(this=where.this, expression=extra))
        return trees

    monkeypatch.setattr(sqlglot, "parse", fake)
    result = make_guard(dialect).check_write("UPDATE orders SET status = 'x' WHERE id = 1", CONTEXT)
    assert result.codes == {ViolationCode.WRITE_NOT_ALLOWED}
    assert any("references another table: customers" in d for d in details(result))


# --- 2: row-filter columns ---------------------------------------------------------------


@pytest.mark.parametrize("dialect", DIALECTS)
def test_filter_column_in_update_is_a_policy_error(dialect: str) -> None:
    with pytest.raises(PolicyError, match="row filter"):
        make_guard(dialect, writes={"tables": {"orders": {"update": ["status", "tenant_id"]}}})
    with pytest.raises(PolicyError, match="row filter"):
        make_guard(
            dialect,
            row_filters={"orders": "tenant_id = {user.tenant_id} AND status <> 'archived'"},
            writes={"tables": {"orders": {"update": ["status"]}}},
        )


@pytest.mark.parametrize("dialect", DIALECTS)
def test_set_of_a_filter_column_is_rejected_at_check_time(dialect: str) -> None:
    guard = make_guard(dialect)
    compiled = guard._compiled
    assert compiled.writes is not None
    widened = {
        table: replace(rules, update=rules.update | {"tenant_id"})
        for table, rules in compiled.writes.tables.items()
    }
    guard._compiled = replace(compiled, writes=replace(compiled.writes, tables=widened))
    result = guard.check_write("UPDATE orders SET tenant_id = 8 WHERE id = 42", CONTEXT)
    assert result.codes == {ViolationCode.WRITE_NOT_ALLOWED}
    assert any("row filter depends on it" in d for d in details(result))
    plain = make_guard(dialect).check_write(
        "UPDATE orders SET tenant_id = 8 WHERE id = 42", CONTEXT
    )
    assert not plain.ok  # a filter column is never writable, listed or not


# --- 3: audit ----------------------------------------------------------------------------


class StubAudit:
    def __init__(self, *, strict: bool, delivered: bool) -> None:
        self.strict = strict
        self.delivered = delivered
        self.calls: list[dict[str, Any]] = []

    def record(self, **kwargs: Any) -> bool:
        kwargs["violation_codes"] = list(kwargs["violation_codes"])
        self.calls.append(kwargs)
        return self.delivered


def with_audit(dialect: str, stub: StubAudit) -> Guard:
    guard = make_guard(dialect)
    guard._audit = stub  # type: ignore[assignment]
    guard._fingerprint = "fp"
    return guard


@pytest.mark.parametrize("dialect", DIALECTS)
def test_check_write_is_recorded_with_operation_and_table(dialect: str) -> None:
    stub = StubAudit(strict=False, delivered=True)
    guard = with_audit(dialect, stub)
    assert guard.check_write("UPDATE orders SET status = 'x' WHERE id = 1", CONTEXT).ok
    assert len(stub.calls) == 1
    call = stub.calls[0]
    assert call["allowed"] is True
    assert call["tables"] == {"update:orders"}
    assert call["policy_fingerprint"] == "fp"
    guard.check_write("UPDATE orders SET total = 1 WHERE id = 1", CONTEXT)
    assert stub.calls[1]["allowed"] is False
    assert stub.calls[1]["violation_codes"] == [ViolationCode.WRITE_COLUMN_NOT_ALLOWED.value]


@pytest.mark.parametrize("dialect", DIALECTS)
def test_callable_audit_receives_write_decisions(dialect: str) -> None:
    events: list[Any] = []
    guard = make_guard(dialect, audit=events.append)
    guard.check_write("DELETE FROM orders WHERE id = 1", CONTEXT)
    assert len(events) == 1
    assert "orders" in repr(events[0])


@pytest.mark.parametrize("dialect", DIALECTS)
def test_strict_audit_fails_closed_for_writes(dialect: str) -> None:
    stub = StubAudit(strict=True, delivered=False)
    guard = with_audit(dialect, stub)
    result = guard.check_write("UPDATE orders SET status = 'x' WHERE id = 1", CONTEXT)
    assert not result.ok
    assert result.codes == {ViolationCode.AUDIT_FAILURE}
    assert result.operation == "update" and result.table == "orders"
    rejected = guard.check_write("UPDATE orders SET total = 1 WHERE id = 1", CONTEXT)
    assert rejected.codes == {ViolationCode.WRITE_COLUMN_NOT_ALLOWED}


@pytest.mark.parametrize("dialect", DIALECTS)
def test_non_strict_audit_failure_does_not_block(dialect: str) -> None:
    stub = StubAudit(strict=False, delivered=False)
    result = with_audit(dialect, stub).check_write(
        "UPDATE orders SET status = 'x' WHERE id = 1", CONTEXT
    )
    assert result.ok


# --- 5: predicates without a column ------------------------------------------------------


@pytest.mark.parametrize(
    ("dialect", "condition"),
    [
        ("postgres", "1 = 1"),
        ("postgres", "TRUE"),
        ("postgres", "'a' = 'a'"),
        ("tsql", "1 = 1"),
        ("tsql", "2 > 1 AND 3 > 2"),
    ],
)
def test_where_without_a_column_is_rejected(dialect: str, condition: str) -> None:
    guard = make_guard(dialect)
    for sql in (
        f"DELETE FROM orders WHERE {condition}",
        f"UPDATE orders SET status = 'x' WHERE {condition}",
    ):
        result = guard.check_write(sql, CONTEXT)
        assert result.codes == {ViolationCode.MISSING_WHERE}, sql
        assert any("references no column of orders" in d for d in details(result))
        assert result.row_cap_enforced is False
    relaxed = make_guard(dialect, writes={"require_where": False})
    assert relaxed.check_write(f"DELETE FROM orders WHERE {condition}", CONTEXT).ok


# --- 7: never raises ---------------------------------------------------------------------


@pytest.mark.parametrize("dialect", DIALECTS)
def test_unexpected_exceptions_become_rejections(
    dialect: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("boom")

    monkeypatch.setattr("sqlguardllm.rules.writes.check_functions", boom)
    result = make_guard(dialect).check_write("UPDATE orders SET status = 'x' WHERE id = 1", CONTEXT)
    assert not result.ok
    assert result.codes == {ViolationCode.WRITE_NOT_ALLOWED}
    assert details(result) == ["the statement could not be analyzed"]
    assert result.row_cap_enforced is False


@pytest.mark.parametrize("dialect", DIALECTS)
@pytest.mark.parametrize(
    "where",
    ["id = 1" + " + 1" * 3000, "id = " + "(" * 2000 + "1" + ")" * 2000],
)
def test_deep_nesting_never_raises(dialect: str, where: str) -> None:
    result = make_guard(dialect).check_write(
        f"UPDATE orders SET status = 'x' WHERE {where}", CONTEXT
    )
    assert isinstance(result, WriteCheckResult)
    if not result.ok:
        assert result.codes <= {ViolationCode.PARSE_ERROR, ViolationCode.WRITE_NOT_ALLOWED}


# --- 9: duplicate tables -----------------------------------------------------------------


@pytest.mark.parametrize("dialect", DIALECTS)
def test_duplicate_normalized_write_tables_are_a_policy_error(dialect: str) -> None:
    with pytest.raises(PolicyError, match="more than one entry"):
        make_guard(
            dialect,
            writes={
                "tables": {
                    "orders": {"update": ["status"]},
                    "ORDERS": {"delete": True},
                }
            },
        )
