"""Reads and calls of one engine only (rules/engine_reads.py), found by attacking the real ones."""

from __future__ import annotations

from typing import Any

import pytest

from sqlguardllm import Guard, Policy, ViolationCode
from sqlguardllm.rules.limit import current_limit

HIDDEN = ViolationCode.HIDDEN_COLUMN
TABLE = ViolationCode.TABLE_NOT_ALLOWED
FUNCTION = ViolationCode.DENIED_FUNCTION
WRITE = ViolationCode.WRITE_OPERATION


def guard(dialect: str, **extra: Any) -> Guard:
    options: dict[str, Any] = {
        "tables": {"customers", "products", "orders"},
        "hidden_columns": {"customers.ssn"},
        "masked_columns": {"customers.email": "partial"},
        "row_filters": {"orders": "tenant_id = 1"},
        "max_rows": 50,
    }
    return Guard(Policy(dialect=dialect, **{**options, **extra}))


@pytest.mark.parametrize(
    ("dialect", "sql", "code"),
    [
        # Constructs that read the whole table they wrap
        *(
            (d, f"SELECT n FROM customers {a}MATCH_RECOGNIZE (MEASURES A.{c} AS n"
                " ALL ROWS PER MATCH PATTERN (A) DEFINE A AS 1 = 1)", HIDDEN)
            for d in ("trino", "oracle", "snowflake")
            for a in ("", "c ")
            for c in ("ssn", "email", "name")
        ),
        ("duckdb", "SELECT * FROM (PIVOT customers ON ssn USING COUNT(*))", HIDDEN),
        ("duckdb", "SELECT * FROM (PIVOT customers ON city USING MAX(email))", HIDDEN),
        ("duckdb", "SELECT v FROM (UNPIVOT customers ON ssn INTO NAME k VALUE v)", HIDDEN),
        # ClickHouse: columns by pattern or by a name in WITH
        ("clickhouse", "SELECT c.COLUMNS('ss.') FROM customers c", HIDDEN),
        ("clickhouse", "SELECT shop.customers.COLUMNS('ss.') FROM shop.customers", HIDDEN),
        ("clickhouse", "SELECT c.columns(ssn) FROM customers c", HIDDEN),
        ("clickhouse", "WITH ssn AS x SELECT x FROM customers", HIDDEN),
        ("clickhouse", "WITH upper(c.SSN) AS x SELECT x FROM customers c", HIDDEN),
        ("clickhouse", "WITH email AS x SELECT x FROM customers", HIDDEN),
        ("clickhouse", "WITH tuple(*) AS x SELECT x FROM customers", HIDDEN),
        ("clickhouse", "SELECT id FROM (WITH ssn AS x SELECT x AS id FROM customers)", HIDDEN),
        # ClickHouse: a table after IN, also one whose rows are filtered
        ("clickhouse", "SELECT id FROM products WHERE id IN employees", TABLE),
        ("clickhouse", "SELECT id FROM products WHERE id IN (employees)", TABLE),
        ("clickhouse", "SELECT id FROM products WHERE id IN ((employees))", TABLE),
        ("clickhouse", "SELECT id FROM products WHERE id NOT IN shop.employees", TABLE),
        ("clickhouse", "SELECT id FROM products WHERE id GLOBAL IN `employees`", TABLE),
        ("clickhouse", "SELECT id FROM products WHERE id IN orders", TABLE),
        (
            "clickhouse",
            "SELECT id FROM products WHERE id IN employees AND 1 IN"
            " (WITH employees AS (SELECT 1) SELECT * FROM employees)",
            TABLE,
        ),
        ("clickhouse", "SELECT globalIn(id, employees) FROM products", FUNCTION),
        ("clickhouse", "SELECT joinGet('shop.j', 'name', 1)", FUNCTION),
        ("clickhouse", "SELECT dictGetStringOrDefault('shop.d', 'token', 1, '')", FUNCTION),
        ("clickhouse", "SELECT id FROM orders SETTINGS max_execution_time = 0", WRITE),
        ("clickhouse", "SELECT id FROM (SELECT id FROM orders SETTINGS log_queries = 0)", WRITE),
        # Oracle: paths, packages, and calls without parentheses
        ("oracle", "SELECT DBURITYPE('/HR/EMPLOYEES').getXML() FROM dual", FUNCTION),
        ("oracle", "SELECT SYS.\"DBURITYPE\"('/HR/EMPLOYEES').getClob() FROM dual", FUNCTION),
        ("oracle", "SELECT SYS.URIFACTORY.getUri('/oradb/HR/E').getClob() FROM dual", FUNCTION),
        ("oracle", "SELECT \"DBMS_METADATA\".GET_DDL('TABLE', 'E') FROM dual", FUNCTION),
        ("oracle", "SELECT SYS.DBMS_LOCK.REQUEST(1) FROM dual", FUNCTION),
        ("oracle", "SELECT DBMS_FLASHBACK.GET_SYSTEM_CHANGE_NUMBER FROM dual", FUNCTION),
        ("oracle", "SELECT UTL_HTTP.REQUEST('http://x') FROM dual", FUNCTION),
        ("oracle", "SELECT id FROM products WHERE XMLEXISTS('collection(\"x\")')", FUNCTION),
        ("oracle", "SELECT XMLTYPE('<a/>').transform(XMLTYPE('<b/>')) FROM dual", FUNCTION),
        ("oracle", "SELECT p.id, s.NEXTVAL FROM products p", FUNCTION),
        ("snowflake", "SELECT s.NEXTVAL", FUNCTION),
        ("duckdb", "SELECT nextval('s')", FUNCTION),
        ("duckdb", "SELECT setval('s', 9)", FUNCTION),
        ("duckdb", "SELECT current_setting('s3_secret_access_key')", FUNCTION),
        ("trino", "SELECT ai_gen(name) FROM products", FUNCTION),
    ],
)  # fmt: skip
def test_refused(dialect: str, sql: str, code: ViolationCode) -> None:
    schema = {"default_schema": "shop"} if "shop.customers" in sql else {}
    result = guard(dialect, **schema).check(sql)
    assert not result.ok, result.sql
    assert code in result.codes, result.messages


def test_a_denied_function_of_the_policy_is_found_without_parentheses() -> None:
    strict = guard("oracle", extra_denied_functions={"staff_report"})
    for call in ("staff_report", "hr.staff_report", '"STAFF_REPORT"'):
        assert strict.check(f"SELECT {call} FROM dual").codes == {FUNCTION}


@pytest.mark.parametrize(
    ("dialect", "sql"),
    [
        ("trino", "SELECT n FROM orders MATCH_RECOGNIZE (MEASURES A.note AS n"
                  " ALL ROWS PER MATCH PATTERN (A) DEFINE A AS 1 = 1)"),
        ("trino", "SELECT n FROM (SELECT id, city FROM customers) MATCH_RECOGNIZE (MEASURES A.city"
                  " AS n ALL ROWS PER MATCH PATTERN (A) DEFINE A AS 1 = 1)"),
        ("duckdb", "SELECT * FROM (PIVOT orders ON status USING SUM(total))"),
        ("clickhouse", "WITH toDate(created_on) AS d SELECT d, COUNT(*) FROM orders GROUP BY d"),
        ("clickhouse", "WITH upper(city) AS x SELECT x FROM customers"),
        ("clickhouse", "WITH c AS (SELECT id FROM products) SELECT id FROM orders WHERE id IN c"),
        ("clickhouse", "SELECT id FROM products WHERE id IN (1, 2)"),
        ("clickhouse", "SELECT id FROM products WHERE id IN (1)"),
        ("clickhouse", "SELECT id FROM products WHERE id IN (SELECT product_id FROM orders)"),
        ("clickhouse", "SELECT id FROM orders FORMAT JSON"),
        ("oracle", "SELECT DBMS_LOB.SUBSTR(note, 100, 1) FROM orders"),
        ("oracle", "SELECT SYS.DBMS_LOB.GETLENGTH(note) FROM orders"),
        ("oracle", "SELECT DBMS_RANDOM.VALUE FROM dual"),
        ("oracle", "SELECT benchmark, sleep FROM products"),
        ("postgres", "SELECT id FROM products p WHERE id IN (1)"),
    ],
)  # fmt: skip
def test_still_allowed(dialect: str, sql: str) -> None:
    result = guard(dialect).check(sql)
    assert result.ok, result.messages


def test_limit_by_does_not_replace_the_row_limit() -> None:
    result = guard("clickhouse").check("SELECT id FROM orders LIMIT 1000 BY id")
    assert result.sql == (
        "SELECT * FROM (SELECT id FROM (SELECT * FROM orders WHERE tenant_id = 1) AS orders"
        " LIMIT 1000 BY id) AS sqlguard_rows LIMIT 50"
    )


@pytest.mark.parametrize(("written", "limit"), [("", 50), (" LIMIT 7", 7), (" LIMIT 900", 50)])
def test_trino_keeps_the_order_of_a_set_operation(written: str, limit: int) -> None:
    sql = "SELECT name FROM products UNION SELECT city FROM customers ORDER BY 1"
    checked = guard("trino").check(sql + written)
    assert checked.sql == f"{sql} LIMIT {limit}"


@pytest.mark.parametrize(
    ("written", "sent"),
    [
        ("CROSS APPLY (SELECT 1 AS v FROM dual) x", "CROSS APPLY (SELECT 1 AS v FROM dual) x"),
        ("OUTER APPLY (SELECT 1 AS v FROM dual) x", "OUTER APPLY (SELECT 1 AS v FROM dual) x"),
        (", LATERAL (SELECT 1 AS v FROM dual) x", ", LATERAL (SELECT 1 AS v FROM dual) x"),
    ],
)
def test_oracle_lateral_is_written_as_oracle_reads_it(written: str, sent: str) -> None:
    joined = f" {written}".replace(" ,", ",")
    result = guard("oracle").check(f"SELECT x.v FROM products p{joined}")
    assert result.ok and sent in str(result.sql) and " AS x" not in str(result.sql)


def test_a_limit_per_group_is_not_reported_as_the_limit() -> None:
    import sqlglot  # noqa: PLC0415

    assert current_limit(sqlglot.parse_one("SELECT 1 LIMIT 3 BY a", dialect="clickhouse")) is None
