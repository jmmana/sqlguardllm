"""Controlled writes: WritePolicy and Guard.check_write()."""

from __future__ import annotations

from typing import Any

import pytest

from sqlguardllm import Guard, Policy, PolicyError, ViolationCode, WritePolicy

CONTEXT = {"user": {"tenant_id": 7}}


def make_guard(**overrides: Any) -> Guard:
    writes: dict[str, Any] = {
        "tables": {"orders": {"update": ["status", "notes"], "insert": True, "delete": False}},
        "max_rows": 50,
        "require_where": True,
    }
    writes.update(overrides.pop("writes", {}))
    values: dict[str, Any] = {
        "dialect": "tsql",
        "tables": {"orders", "customers"},
        "hidden_columns": {"orders.secret"},
        "row_filters": {"orders": "tenant_id = {user.tenant_id}"},
        "writes": writes,
    }
    values.update(overrides)
    return Guard(Policy(**values))


def test_writes_are_off_by_default() -> None:
    guard = Guard(Policy(dialect="tsql", tables={"orders"}))
    result = guard.check_write("UPDATE orders SET status = 'x' WHERE id = 1")
    assert result.codes == {ViolationCode.WRITE_NOT_ALLOWED}


def test_check_still_rejects_writes_when_writes_are_enabled() -> None:
    result = make_guard().check("UPDATE orders SET status = 'x' WHERE id = 1", CONTEXT)
    assert not result.ok


def test_update_gets_the_row_filter_anded_in() -> None:
    result = make_guard().check_write("UPDATE orders SET status = 'x' WHERE id = 42", CONTEXT)
    assert result.ok, result.messages
    assert result.operation == "update"
    assert result.table == "orders"
    assert result.sql is not None
    assert "id = 42" in result.sql and "tenant_id = 7" in result.sql
    assert result.applied_filters


def test_or_in_the_user_predicate_cannot_escape_the_filter() -> None:
    result = make_guard().check_write("DELETE FROM orders WHERE id = 1 OR 1 = 1", CONTEXT)
    assert result.codes == {ViolationCode.WRITE_NOT_ALLOWED}  # delete is false for orders
    guard = make_guard(writes={"tables": {"orders": {"delete": True}}})
    result = guard.check_write("DELETE FROM orders WHERE id = 1 OR 1 = 1", CONTEXT)
    assert result.ok and result.sql is not None
    assert "(id = 1 OR 1 = 1) AND (tenant_id = 7)" in result.sql


def test_missing_context_fails_closed() -> None:
    result = make_guard().check_write("UPDATE orders SET status = 'x' WHERE id = 1")
    assert result.codes == {ViolationCode.MISSING_CONTEXT}


def test_missing_where() -> None:
    result = make_guard().check_write("UPDATE orders SET status = 'x'", CONTEXT)
    assert result.codes == {ViolationCode.MISSING_WHERE}
    relaxed = make_guard(writes={"require_where": False})
    assert relaxed.check_write("UPDATE orders SET status = 'x'", CONTEXT).ok


def test_column_not_allowed() -> None:
    result = make_guard().check_write("UPDATE orders SET total = 0 WHERE id = 1", CONTEXT)
    assert result.codes == {ViolationCode.WRITE_COLUMN_NOT_ALLOWED}


def test_hidden_column_cannot_be_used_as_oracle() -> None:
    result = make_guard().check_write("UPDATE orders SET status = 'x' WHERE secret = 'a'", CONTEXT)
    assert ViolationCode.HIDDEN_COLUMN in result.codes


def test_table_not_in_write_policy() -> None:
    result = make_guard().check_write("UPDATE customers SET name = 'x' WHERE id = 1", CONTEXT)
    assert result.codes == {ViolationCode.WRITE_NOT_ALLOWED}


@pytest.mark.parametrize(
    "sql",
    [
        "DROP TABLE orders",
        "TRUNCATE TABLE orders",
        "MERGE INTO orders USING x ON 1 = 1 WHEN MATCHED THEN DELETE",
        "SELECT * FROM orders",
        "UPDATE orders SET status = 'x' WHERE id = 1; DELETE FROM orders WHERE id = 2",
        "UPDATE orders SET status = 'x' FROM customers WHERE orders.id = customers.id",
        "UPDATE orders SET status = 'x' OUTPUT inserted.* INTO audit WHERE id = 1",
        "WITH c AS (SELECT 1 AS id) UPDATE orders SET status = 'x' WHERE id IN (SELECT id FROM c)",
        "UPDATE orders SET status = 'x' WHERE id IN (SELECT id FROM customers)",
        "UPDATE orders SET status = (SELECT name FROM customers) WHERE id = 1",
        "INSERT INTO orders (status) SELECT name FROM customers",
        "INSERT INTO orders VALUES (1, 'x')",
    ],
)
def test_unsupported_shapes_are_rejected(sql: str) -> None:
    guard = make_guard(writes={"tables": {"orders": {"update": ["status"], "insert": True}}})
    assert not guard.check_write(sql, CONTEXT).ok


def test_insert_gets_the_filter_value_injected() -> None:
    result = make_guard().check_write(
        "INSERT INTO orders (status, notes) VALUES ('new', 'hi')", CONTEXT
    )
    assert result.ok, result.messages
    assert result.sql is not None
    assert "tenant_id" in result.sql and "7" in result.sql


def test_insert_cannot_write_another_tenant() -> None:
    result = make_guard().check_write(
        "INSERT INTO orders (status, tenant_id) VALUES ('new', 8)", CONTEXT
    )
    assert result.codes == {ViolationCode.WRITE_NOT_ALLOWED}
    ok = make_guard().check_write(
        "INSERT INTO orders (status, tenant_id) VALUES ('new', 7)", CONTEXT
    )
    assert ok.ok, ok.messages


def test_insert_too_many_rows() -> None:
    guard = make_guard(writes={"max_rows": 1})
    result = guard.check_write("INSERT INTO orders (status) VALUES ('a'), ('b')", CONTEXT)
    assert result.codes == {ViolationCode.TOO_MANY_ROWS}


def test_denied_function_in_a_write() -> None:
    result = make_guard().check_write(
        "UPDATE orders SET notes = xp_cmdshell('dir') WHERE id = 1", CONTEXT
    )
    assert ViolationCode.DENIED_FUNCTION in result.codes


def test_garbage_never_raises() -> None:
    guard = make_guard()
    assert not guard.check_write("UPDATE UPDATE ((", CONTEXT).ok
    assert not guard.check_write("", CONTEXT).ok


def test_write_policy_validation() -> None:
    with pytest.raises(PolicyError):
        WritePolicy(tables={})
    with pytest.raises(PolicyError):
        WritePolicy(tables={"orders": {"insert": "yes"}})
    with pytest.raises(PolicyError):
        WritePolicy(tables={"orders": {"nope": True}})
    with pytest.raises(PolicyError):
        WritePolicy(tables={"orders": {}}, max_rows=0)
    with pytest.raises(PolicyError):
        WritePolicy(tables={"orders": {}}, approval="maybe")  # type: ignore[arg-type]
    with pytest.raises(PolicyError):
        Guard(Policy(dialect="tsql", tables={"a"}, writes={"tables": {"b": {"insert": True}}}))
    assert WritePolicy(tables={"orders": {}}).approval == "required"


def test_policy_from_dict_accepts_writes() -> None:
    policy = Policy.from_dict(
        {"dialect": "tsql", "writes": {"tables": {"orders": {"insert": True}}, "max_rows": 5}}
    )
    assert isinstance(policy.writes, WritePolicy)
    assert policy.writes.max_rows == 5
