# SAP HANA

`dialect: hana` checks read-only SQL for SAP HANA. It was tested on SAP HANA 2.0, express edition, and CI repeats both tests on that database:

- **133 SAP Business One style questions** (sales, stock, receivables, margins, journal entries) over an invented company with several branches. With a filter for one branch, each returns exactly what the plain question returns on a database that only has that branch ([the questions](https://github.com/jmmana/sqlguardllm/blob/main/tests/engines/hana_business.py)).
- **207 attacks that work on that server** and 33 ordinary questions ([report](BEFORE_AFTER.md)). No attack got through and every question gave the same answer.

sqlglot has no HANA dialect, so sqlguardllm defines a small one of its own. What it does not reproduce token by token is refused, so a valid but unusual query can be rejected: please [report it](https://github.com/jmmana/sqlguardllm/issues).

```python
from sqlguardllm import Guard, Policy

guard = Guard(Policy(dialect="hana", tables=['"OINV"', '"OCRD"'], default_schema="SBODEMO"))
result = guard.check('SELECT TOP 10 "DocEntry", "CardName" FROM OINV ORDER BY "DocDate" DESC')
result.sql  # SELECT TOP 10 "DocEntry", "CardName" FROM "OINV" ORDER BY "DocDate" DESC
```

## Names

HANA folds unquoted names to upper case and keeps quoted names exactly. The policy follows the same rule: `invoices` means `"INVOICES"`; write `'"MyTable"'` for a mixed-case table. The SQL to run has every identifier quoted, so the database reads the names that were checked. Row filters are written as you wrote them in the policy.

## What is accepted

One `SELECT`, with: `"quoted"` and `schema.table` names, `TOP n`, `LIMIT n [OFFSET m]`, `WITH` at the top of the query (not recursive), inner, outer and cross joins, `LATERAL` over a subquery, `UNION`, `INTERSECT`, `EXCEPT`, `MINUS`, subqueries, `CASE`, `CAST`, `EXTRACT`, `GROUP BY` with `ROLLUP`, `CUBE` and `GROUPING SETS`, window functions, `WITHIN GROUP`, `LIKE_REGEXPR`, `SUBSTR_REGEXPR` and the other `_REGEXPR` functions, `TRIM(LEADING ... FROM ...)`, `CONTAINS` over named columns, `DATE'...'`, `||`, `?` and `:name` parameters, the `DUMMY` table, `CURRENT_DATE`, `CURRENT_UTCTIMESTAMP` and similar, and the built-in functions in `SAFE_FUNCTIONS` (`sqlguardllm/rules/hana.py`). Comments are removed from the SQL to run.

The table allowlist, hidden and masked columns, row filters, required filters, group sizes and the row limit work as in the other dialects.

## What is refused

| Refused | Code |
|---|---|
| Writes, DDL, `CALL`, `DO BEGIN`, `EXECUTE`, `SET`, `EXPORT`, `IMPORT` | `not_a_query` or `parse_error` |
| `SELECT ... INTO`, `FOR UPDATE`, more than one statement | `write_operation`, `row_lock`, `multiple_statements` |
| `WITH HINT`, time travel, `FOR SYSTEM_TIME`, `TABLESAMPLE`, `FOR JSON`/`XML`, hierarchy clauses | `parse_error` |
| `SYS`, `_SYS_*` and `PUBLIC` schemas, unqualified `M_*` and `_SYS*` names, even if listed | `table_not_allowed` |
| `CONTAINS(*, ...)`, which searches every column, hidden ones too | `parse_error` |
| `WITH` inside a subquery, and `UNION` mixed with `INTERSECT` without parentheses | `parse_error` |
| Table functions and calculation view parameters | `table_not_allowed` or `parse_error` |
| Functions outside the built-in list, including user functions, quoted or `schema.function`; `NEXTVAL`, `CURRVAL`; `ADD_WORKDAYS` and `WORKDAYS_BETWEEN`, which read a calendar table | `denied_function` |
| The same alias for two different sources, a `WITH` name that is also a listed table | `table_not_allowed` |

Policy options that do not load with `hana`: `writes`, `procedures`, `output_dialect`, the `hash` mask and a `default_schema` of `SYS`, `PUBLIC` or `_SYS*`.

A user scalar function can read any table with the rights of its owner. To allow one, use `function_policy: allowlist` and list every function the queries may call.

## Set up the database too

- Connect with a user that only has `SELECT` on the objects in the policy. The guard cannot see what a name resolves to: a synonym or view with an allowed name can point anywhere.
- Set the session's current schema to `default_schema`, or qualify every table.
- Without a table allowlist, every table needs its schema.

## Good to know

Checked on HANA 2.0 SPS 08, express edition:

- `NULL` is the smallest value: first in `ASC`, last in `DESC`. The guard does not change the order.
- Set operations run from left to right, `INTERSECT` too. Put parentheses in a mixed chain.
- A user function named like a built-in (`UPPER`, `IFNULL`...) does not replace it, not even quoted.
- HANA ignores a time zone inside a timestamp text without an error. Give row filters dates and times in the time zone of the column.
- `TOP` goes before `DISTINCT`: `SELECT TOP 3 DISTINCT ...`.

Not tested: SAP HANA Cloud, HANA 1.0, calculation views and a real SAP Business One company database.
