"""The procedure rules, at the parsing level (the Guard wiring has its own tests)."""

from __future__ import annotations

import sqlglot
from sqlglot import exp

from sqlguardllm import Guard, Policy
from sqlguardllm.result import ViolationCode
from sqlguardllm.rules.procedures import (
    check_procedure_statement,
    compile_procedures,
    is_procedure_statement,
)

RAW = {
    "dbo.SalesByRegion": {
        "params": {"@region": "nvarchar(50)", "@year": "int"},
    },
    "public.refresh_totals": {"params": {"n": "int", "label": "text"}},
}
CONTEXT: dict[str, object] = {}


def _run(sql: str, dialect: str) -> tuple[str | None, set[ViolationCode]]:
    node = sqlglot.parse_one(sql, read=dialect)
    assert is_procedure_statement(node)
    procedures = compile_procedures(RAW, None)
    text, problems = check_procedure_statement(node, procedures, None, CONTEXT, "en", dialect)
    return text, {p.code for p in problems}


def test_exec_valid() -> None:
    text, codes = _run("EXEC dbo.SalesByRegion @region = N'North', @year = 2026", "tsql")
    assert not codes
    assert text is not None and "dbo.SalesByRegion" in text and "2026" in text


def test_exec_unlisted() -> None:
    _, codes = _run("EXEC dbo.Other @a = 1", "tsql")
    assert codes == {ViolationCode.PROCEDURE_NOT_ALLOWED}


def test_exec_positional_rejected() -> None:
    _, codes = _run("EXEC dbo.SalesByRegion N'North', 2026", "tsql")
    assert codes == {ViolationCode.PROCEDURE_PARAM_INVALID}


def test_exec_wrong_type() -> None:
    _, codes = _run("EXEC dbo.SalesByRegion @region = N'North', @year = 'x'", "tsql")
    assert codes == {ViolationCode.PROCEDURE_PARAM_INVALID}


def test_exec_dynamic_sql() -> None:
    _, codes = _run("EXEC(@sql)", "tsql")
    assert codes == {ViolationCode.PROCEDURE_NOT_ALLOWED}


def test_exec_sp_executesql() -> None:
    _, codes = _run("EXEC sp_executesql @stmt", "tsql")
    assert codes == {ViolationCode.PROCEDURE_NOT_ALLOWED}


def test_exec_linked_server() -> None:
    _, codes = _run("EXEC ('select 1') AT linked", "tsql")
    assert codes == {ViolationCode.PROCEDURE_NOT_ALLOWED}


def test_call_valid() -> None:
    text, codes = _run("CALL public.refresh_totals(n => 1, label => 'a')", "postgres")
    assert not codes
    assert text is not None and text.startswith("CALL public.refresh_totals(")


def test_call_unlisted() -> None:
    _, codes = _run("CALL public.drop_all(n => 1)", "postgres")
    assert codes == {ViolationCode.PROCEDURE_NOT_ALLOWED}


def test_call_positional_rejected() -> None:
    _, codes = _run("CALL public.refresh_totals(1, 'a')", "postgres")
    assert codes == {ViolationCode.PROCEDURE_PARAM_INVALID}


def test_bound_parameter_cannot_be_set_by_model() -> None:
    procedures = compile_procedures(
        {"dbo.P": {"params": {"@a": "int", "@tenant_id": {"bind": "{user.tenant_id}"}}}}, None
    )
    node = sqlglot.parse_one("EXEC dbo.P @a = 1, @tenant_id = 9", read="tsql")
    assert isinstance(node, exp.Execute)
    _, problems = check_procedure_statement(
        node, procedures, None, {"user": {"tenant_id": 5}}, "en", "tsql"
    )
    assert {p.code for p in problems} == {ViolationCode.PROCEDURE_PARAM_INVALID}


def test_bound_parameter_injected() -> None:
    procedures = compile_procedures(
        {"dbo.P": {"params": {"@a": "int", "@tenant_id": {"bind": "{user.tenant_id}"}}}}, None
    )
    node = sqlglot.parse_one("EXEC dbo.P @a = 1", read="tsql")
    text, problems = check_procedure_statement(
        node, procedures, None, {"user": {"tenant_id": 5}}, "en", "tsql"
    )
    assert not problems
    assert text is not None and "@tenant_id = 5" in text


def test_a_plain_query_still_works_when_procedures_are_configured() -> None:
    guard = Guard(Policy(dialect="tsql", procedures={"dbo.P": {"params": {"@a": "int"}}}))
    assert guard.check("SELECT 1").ok


def test_the_unicode_prefix_of_a_text_value_is_kept() -> None:
    guard = Guard(Policy(dialect="tsql", procedures={"dbo.P": {"params": {"@a": "nvarchar(20)"}}}))
    result = guard.check("EXEC dbo.P @a = N'Bogotá'")
    assert result.ok
    assert result.sql is not None and "N'Bogotá'" in result.sql


def test_postgres_call_needs_named_arguments() -> None:
    guard = Guard(Policy(dialect="postgres", procedures={"public.p": {"params": {"a": "int"}}}))
    assert guard.check("CALL public.p(a => 1)").ok
    assert guard.check("CALL public.p(1)").codes == {ViolationCode.PROCEDURE_PARAM_INVALID}
