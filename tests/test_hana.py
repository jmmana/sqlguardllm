"""SAP HANA (experimental): policy limits, rewriting and the refusals no corpus case covers.

Nothing here runs on a real HANA database. See docs/HANA.md.
"""

from __future__ import annotations

import datetime
from typing import Any

import pytest

from conftest import CONTEXT, standard_policy
from sqlguardllm import Guard, Policy, PolicyError, ViolationCode


def guard(**overrides: Any) -> Guard:
    return Guard(standard_policy("hana", **overrides))


def codes(sql: str, **overrides: Any) -> set[ViolationCode]:
    return set(guard(**overrides).check(sql, CONTEXT).codes)


@pytest.mark.parametrize(
    "options",
    [
        {"writes": {"tables": {"invoices": {"insert": True}}}},
        {"procedures": {"refresh": {"params": {}}}},
        {"output_dialect": "postgres"},
        {"default_schema": "SYS"},
        {"default_schema": "public"},
        {"default_schema": "_sys_repo"},
        {"masked_columns": {"customers.name": "hash"}},
    ],
)
def test_policy_options_hana_does_not_take(options: dict[str, Any]) -> None:
    with pytest.raises(PolicyError):
        guard(**options)


def test_no_other_dialect_can_generate_hana() -> None:
    with pytest.raises(PolicyError):
        guard(output_dialect="oracle")
    with pytest.raises(PolicyError):
        Guard(standard_policy("postgres", output_dialect="hana"))


def test_writes_are_refused() -> None:
    result = guard().check_write("DELETE FROM invoices WHERE id = 1", CONTEXT)
    assert not result.ok


def test_identifiers_are_sent_as_the_names_that_were_checked() -> None:
    result = guard().check('select Id, "Total" as "Sum" from Invoices i', CONTEXT)
    assert result.ok, result.messages
    assert result.sql == (
        'SELECT "ID", "Total" AS "Sum" FROM (SELECT * FROM "INVOICES" '
        'WHERE branch_id IN (1, 2)) AS "I" LIMIT 1000'
    )
    assert result.tables == {"INVOICES"}


def test_default_schema_and_qualified_names() -> None:
    policy = Policy(dialect="hana", tables=["sales.orders"], default_schema="sales")
    for sql in ("SELECT id FROM orders", 'SELECT id FROM "SALES"."ORDERS"'):
        assert Guard(policy).check(sql).ok, sql
    assert not Guard(policy).check("SELECT id FROM hr.orders").ok


def test_sap_business_one_names_are_quoted() -> None:
    policy = Policy(dialect="hana", tables=['"OINV"', '"@MY_TABLE"'])
    result = Guard(policy).check('SELECT "DocEntry" FROM "@MY_TABLE" UNION SELECT 1 FROM OINV')
    assert result.ok, result.messages


def test_system_views_are_refused_even_if_listed() -> None:
    policy = Policy(dialect="hana", tables=["SYS.USERS", "M_DATABASE", "PUBLIC.X"])
    for sql in ("SELECT * FROM SYS.USERS", "SELECT * FROM M_DATABASE", "SELECT * FROM PUBLIC.X"):
        assert Guard(policy).check(sql).codes == {ViolationCode.TABLE_NOT_ALLOWED}, sql


def test_without_a_table_list_names_need_a_schema() -> None:
    open_guard = Guard(Policy(dialect="hana"))
    assert not open_guard.check("SELECT * FROM TABLES").ok
    assert open_guard.check("SELECT * FROM sales.orders").ok
    assert open_guard.check("SELECT 1 FROM DUMMY").ok
    assert not open_guard.check("SELECT * FROM SYS.USERS").ok


def test_row_filter_values_are_written_in_hana_syntax() -> None:
    values = [datetime.date(2026, 1, 2), datetime.datetime(2026, 1, 2, 3, 4, 5), "a'\\b", True]
    result = guard().check("SELECT id FROM invoices", {"user": {"branches": values}})
    assert result.sql is not None, result.messages
    assert (
        "IN (CAST('2026-01-02' AS DATE), CAST('2026-01-02 03:04:05' AS TIMESTAMP), 'a''\\b', TRUE)"
    ) in result.sql


def test_pretty_output_keeps_top() -> None:
    result = Guard(standard_policy("hana"), pretty=True).check(
        "SELECT TOP 3 DISTINCT id FROM invoices", CONTEXT
    )
    assert result.sql is not None and "SELECT TOP 3 DISTINCT" in result.sql


def test_masks_and_group_sizes() -> None:
    masked = guard(
        hidden_columns=[],
        masked_columns={"customers.email": "partial"},
        schema={"customers": ["id", "email"]},
    ).check("SELECT * FROM customers", CONTEXT)
    assert masked.sql is not None and "AS NVARCHAR(4000)" in masked.sql
    grouped = guard(aggregate_only={"invoices": 5}).check(
        "SELECT SUM(total) FROM invoices", CONTEXT
    )
    assert grouped.sql is not None and "HAVING COUNT(*) >= 5" in grouped.sql


def test_functions_in_allowlist_mode() -> None:
    options: dict[str, Any] = {
        "function_policy": "allowlist",
        "allowed_functions": ["sales.total_of", "sum"],
    }
    assert not codes("SELECT sales.total_of(id), SUM(total) FROM invoices", **options)
    assert codes("SELECT total_of(id) FROM invoices", **options) == {ViolationCode.DENIED_FUNCTION}
    assert codes("SELECT UPPER(name) FROM invoices", **options) == {ViolationCode.DENIED_FUNCTION}


def test_extra_denied_functions_apply() -> None:
    assert codes("SELECT UPPER(name) FROM customers", extra_denied_functions=["upper"]) == {
        ViolationCode.DENIED_FUNCTION
    }


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT id FROM invoices LIMIT 1, 2",
        "SELECT id FROM invoices LIMIT ?",
        "SELECT TOP ? id FROM invoices",
        "SELECT id FROM invoices FETCH FIRST 1 ROWS ONLY",
        "SELECT id FROM invoices MINUS SELECT id FROM branches",
        "SELECT id % 2 FROM invoices",
        "SELECT CAST(id AS REAL) FROM invoices",
        "SELECT id::INT FROM invoices",
        "SELECT `id` FROM invoices",
        "SELECT [id] FROM invoices",
        "SELECT id FROM (invoices)",
        "SELECT id FROM invoices NATURAL JOIN branches",
        "SELECT id FROM invoices, LATERAL (SELECT 1 FROM DUMMY) x",
        "SELECT a FROM invoices t(a, b)",
        "SELECT * FROM (WITH t AS (SELECT 1 FROM DUMMY) SELECT * FROM t) x",
        "SELECT id FROM invoices GROUP BY ROLLUP(id)",
        "SELECT id FROM invoices WHERE name ILIKE 'x'",
        "SELECT INTERVAL '1' DAY FROM DUMMY",
        "SELECT EXTRACT(EPOCH FROM created_at) FROM invoices",
        "SELECT id FROM invoices QUALIFY ROW_NUMBER() OVER () = 1",
    ],
)
def test_outside_the_supported_subset(sql: str) -> None:
    result = guard().check(sql, CONTEXT)
    assert not result.ok, result.sql
