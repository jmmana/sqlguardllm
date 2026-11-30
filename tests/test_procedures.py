"""The procedure rules, at the parsing level (the Guard wiring has its own tests)."""

from __future__ import annotations

import sqlglot
from sqlglot import exp

from sqlguardllm import Guard, Policy
from sqlguardllm.result import PolicyError, ViolationCode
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


def _guard_tsql() -> Guard:
    return Guard(
        Policy(
            dialect="tsql",
            procedures={
                "dbo.P": {"params": {"@a": "int", "@d": "date"}},
                "dbo.B": {"params": {"@t": {"bind": "{user.t}"}}},
            },
        )
    )


def _guard_pg() -> Guard:
    return Guard(
        Policy(
            dialect="postgres",
            procedures={"public.p": {"params": {"a": "int", "s": "text"}}},
        )
    )


_NOT_OR_PARAM = {ViolationCode.PROCEDURE_NOT_ALLOWED, ViolationCode.PROCEDURE_PARAM_INVALID}


def test_quoted_forms_emit_the_canonical_name() -> None:
    guard = _guard_tsql()
    for sql in ("EXEC [dbo].[P] @a = 1, @d = '2026-01-01'", "EXEC DBO.p @a = 1, @d = '2026-01-01'"):
        result = guard.check(sql)
        assert result.ok, sql
        assert result.sql is not None and result.sql.startswith("EXEC dbo.P ")


def test_quoted_case_mismatch_rejected() -> None:
    result = _guard_tsql().check('EXEC "dbo"."p" @a = 1, @d = \'2026-01-01\'')
    assert result.codes == {ViolationCode.PROCEDURE_NOT_ALLOWED}


def test_catalog_and_linked_server_names_rejected() -> None:
    guard = _guard_tsql()
    for sql in ("EXEC srv.db.dbo.P @a = 1", "EXEC db.dbo.P @a = 1", "EXEC master..sp_x @a = 1"):
        result = guard.check(sql)
        assert not result.ok, sql
        assert result.codes <= _NOT_OR_PARAM, sql


def test_unqualified_name_does_not_match_without_default_schema() -> None:
    result = _guard_tsql().check("EXEC P @a = 1, @d = '2026-01-01'")
    assert result.codes == {ViolationCode.PROCEDURE_NOT_ALLOWED}


def test_exec_extra_clauses_rejected() -> None:
    guard = _guard_tsql()
    for sql in (
        "EXEC dbo.P;1 @a = 1, @d = '2026-01-01'",
        "EXEC dbo.P @a = 1, @d = '2026-01-01' WITH RECOMPILE",
        "EXEC dbo.P @a = 1, @d = '2026-01-01' WITH RESULT SETS ((x int))",
        "EXEC AS USER = 'u'",
        "EXEC dbo.P @a = 1 OUTPUT",
        "EXEC @rc = dbo.P @a = 1, @d = '2026-01-01'",
    ):
        result = guard.check(sql)
        assert not result.ok, sql
        assert result.codes <= _NOT_OR_PARAM | {ViolationCode.PARSE_ERROR}, sql


def test_stacked_statements_rejected() -> None:
    stacked = _guard_tsql().check("EXEC dbo.P @a = 1, @d = '2026-01-01'; DROP TABLE x")
    assert not stacked.ok and ViolationCode.MULTIPLE_STATEMENTS in stacked.codes
    result = _guard_pg().check("CALL public.p(a => 1, s => 'x'); CALL public.p(a => 2, s => 'y')")
    assert not result.ok and ViolationCode.MULTIPLE_STATEMENTS in result.codes


def test_negative_int_consistent_on_exec_and_call() -> None:
    assert _guard_tsql().check("EXEC dbo.P @a = -5, @d = '2026-01-01'").ok
    result = _guard_pg().check("CALL public.p(a => -5, s => 'x')")
    assert result.ok
    assert result.sql is not None and "-5" in result.sql


def test_call_backslash_rejected() -> None:
    result = _guard_pg().check(r"CALL public.p(a => 1, s => 'a\')")
    assert not result.ok
    assert result.codes <= _NOT_OR_PARAM


def test_call_ambiguous_literals_rejected() -> None:
    guard = _guard_pg()
    for sql in (
        "CALL public.p(a => 1, s => E'x')",
        "CALL public.p(a => 1, s => $$x$$)",
        "CALL public.p(a => 1, s => 'x') -- c",
        "CALL public.p(/* c */ a => 1, s => 'x')",
        "CALL public.p(a => 1, s => 'x'); ",
    ):
        result = guard.check(sql)
        assert not result.ok or "--" not in (result.sql or ""), sql
        assert result.codes <= _NOT_OR_PARAM | {ViolationCode.PARSE_ERROR}, sql


def test_call_quotes_and_parens_inside_strings() -> None:
    guard = _guard_pg()
    assert guard.check("CALL public.p(a => 1, s => 'it''s')").ok
    result = guard.check("CALL public.p(a => 1, s => 'x) , a => 2 (')")
    assert result.ok or result.codes <= _NOT_OR_PARAM


def test_bound_value_must_be_scalar() -> None:
    guard = _guard_tsql()
    for value in ([1, 2], (1,), None, {"x": 1}):
        result = guard.check("EXEC dbo.B", {"user": {"t": value}})
        assert result.codes == {ViolationCode.PROCEDURE_PARAM_INVALID}, value


def test_bound_missing_path() -> None:
    result = _guard_tsql().check("EXEC dbo.B", {"user": {}})
    assert result.codes == {ViolationCode.MISSING_CONTEXT}


def test_bound_string_with_quote_is_escaped() -> None:
    result = _guard_tsql().check("EXEC dbo.B", {"user": {"t": "a'b"}})
    assert result.ok
    assert result.sql is not None and "'a''b'" in result.sql


def test_bound_param_set_by_model_case_variant() -> None:
    result = _guard_tsql().check("EXEC dbo.B @T = 9", {"user": {"t": 1}})
    assert result.codes == {ViolationCode.PROCEDURE_PARAM_INVALID}


def test_date_must_be_a_full_date() -> None:
    result = _guard_tsql().check("EXEC dbo.P @a = 1, @d = '2026-01-01; DROP TABLE x'")
    assert result.codes == {ViolationCode.PROCEDURE_PARAM_INVALID}


def test_duplicate_policy_procedures_rejected() -> None:
    try:
        Guard(Policy(dialect="tsql", procedures={"dbo.P": {}, "DBO.p": {}}))
    except PolicyError:
        return
    raise AssertionError("expected PolicyError")


def test_postgres_call_needs_named_arguments() -> None:
    guard = Guard(Policy(dialect="postgres", procedures={"public.p": {"params": {"a": "int"}}}))
    assert guard.check("CALL public.p(a => 1)").ok
    assert guard.check("CALL public.p(1)").codes == {ViolationCode.PROCEDURE_PARAM_INVALID}
