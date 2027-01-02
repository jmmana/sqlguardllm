# SAP HANA (experimental)

`dialect: hana` checks read-only SQL for SAP HANA. It is **experimental** (not covered by the 1.x stability guarantee) and follows SAP's public SQL reference. Joins, `WITH`, `GROUP BY`, `ORDER BY`, window functions, date functions and `LIMIT` were run against SAP HANA 2.0, express edition, with a read-only user. On 2027-01-02 we also sent 189 attacks that work on that server and 33 ordinary questions ([report](BEFORE_AFTER.md)): no attack got through and every question gave the same answer. That run is by hand; the tests in this repository are static.

sqlglot has no HANA dialect, so sqlguardllm defines a small one of its own. What it does not reproduce token by token is refused. Expect valid HANA queries to be rejected; please report them.

```python
from sqlguardllm import Guard, Policy

guard = Guard(Policy(dialect="hana", tables=['"OINV"', '"OCRD"'], default_schema="SBODEMO"))
result = guard.check('SELECT TOP 10 "DocEntry", "CardName" FROM OINV ORDER BY "DocDate" DESC')
result.sql  # SELECT TOP 10 "DocEntry", "CardName" FROM "OINV" ORDER BY "DocDate" DESC
```

## Names

HANA folds unquoted names to upper case and keeps quoted names exactly. The policy follows the same rule: `invoices` means `"INVOICES"`; write `'"MyTable"'` for a mixed-case table. The SQL to run has every identifier quoted, so the database reads the names that were checked. Row filters are written as you wrote them in the policy.

## What is accepted

One `SELECT`, with: `"quoted"` and `schema.table` names, `TOP n`, `LIMIT n [OFFSET m]`, `WITH` at the top of the query (not recursive), inner, outer and cross joins, `UNION`, `INTERSECT`, `EXCEPT`, subqueries, `CASE`, `CAST`, `EXTRACT`, window functions, `||`, `?` and `:name` parameters, the `DUMMY` table, `CURRENT_DATE`, `CURRENT_UTCTIMESTAMP` and similar, and the built-in functions in `SAFE_FUNCTIONS` (`sqlguardllm/rules/hana.py`). Comments are removed from the SQL to run.

The table allowlist, hidden and masked columns, row filters, required filters, group sizes and the row limit work as in the other dialects.

## What is refused

| Refused | Code |
|---|---|
| Writes, DDL, `CALL`, `DO BEGIN`, `EXECUTE`, `SET`, `EXPORT`, `IMPORT` | `not_a_query` or `parse_error` |
| `SELECT ... INTO`, `FOR UPDATE`, more than one statement | `write_operation`, `row_lock`, `multiple_statements` |
| `WITH HINT`, time travel, `FOR SYSTEM_TIME`, `TABLESAMPLE`, `FOR JSON`/`XML`, hierarchy clauses | `parse_error` |
| `SYS`, `_SYS_*` and `PUBLIC` schemas, unqualified `M_*` and `_SYS*` names, even if listed | `table_not_allowed` |
| Table functions and calculation view parameters | `table_not_allowed` or `parse_error` |
| Functions outside the built-in list, including user functions, quoted or `schema.function`; `NEXTVAL`, `CURRVAL` | `denied_function` |
| The same alias for two different sources, a `WITH` name that is also a listed table | `table_not_allowed` |

Policy options that do not load with `hana`: `writes`, `procedures`, `output_dialect`, the `hash` mask and a `default_schema` of `SYS`, `PUBLIC` or `_SYS*`.

A user scalar function can read any table with the rights of its owner. To allow one, use `function_policy: allowlist` and list every function the queries may call.

## Set up the database too

- Connect with a user that only has `SELECT` on the objects in the policy. The guard cannot see what a name resolves to: a synonym or view with an allowed name can point anywhere.
- Set the session's current schema to `default_schema`, or qualify every table.
- Without a table allowlist, every table needs its schema.

## Not verified on a real HANA yet

- That all the accepted syntax runs as written. `ORDER BY ... LIMIT` inside the subquery added around a set operation, `= ANY`, row value `IN` and `N'...'`/`x'...'` literals do.
- How HANA orders `NULL` values and groups mixed `UNION`/`INTERSECT` chains. The order of the query is not changed.
- That no listed built-in function can be replaced by a user function of the same name.
- Which unqualified names resolve to public synonyms of system views besides `M_*`.
- Date and timestamp row filter values (`CAST('...' AS TIMESTAMP)`), in particular with a time zone.
