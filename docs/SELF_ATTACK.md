# We attacked our own library

On 2026-12-28 we set up real databases, took the seat of an AI agent with an ordinary database account, and tried to get past sqlguardllm. **Version 1.2.2 let 35 attacks through. Version 1.2.3 lets none of them through.** This page says what we found, how it was fixed and what is still a limit.

| The same 822 attacks that work without a guard | Got through 1.2.2 | Got through 1.2.3 |
|---|---:|---:|
| PostgreSQL 17 (258) | 22 | 0 |
| SQL Server 2022 (204) | 12 | 0 |
| MySQL 8.4 (192) | 1 | 0 |
| SQLite 3.55 (168) | 0 | 0 |
| **Total** | **35** | **0** |

If you use 1.2.2 or older, upgrade: see the [changelog](https://github.com/jmmana/sqlguardllm/blob/main/CHANGELOG.md) and the [security advisories](https://github.com/jmmana/sqlguardllm/security/advisories).

## What we found

**1. Functions that read tables by themselves.** The query names no table, so the table allowlist had nothing to check. The denied functions included `query_to_xml` but not all of its relatives.

```sql
SELECT database_to_xml_and_xmlschema(true, false, '')  -- every row of every table the user can read
```

*Fix:* we went through the whole function catalog of PostgreSQL 17 with its bundled extensions, and of MySQL 8.4, instead of adding only the ones we had used.

**2. Functions used as tables.** In `FROM` they were refused. Behind `LATERAL` or `CROSS APPLY` nobody asked. SQL Server keeps samples of real values in its statistics, and any user of the table can read them:

```sql
SELECT h.range_high_key FROM products p
CROSS APPLY sys.dm_db_stats_histogram(OBJECT_ID('customers'), 2) h  -- social security numbers
```

*Fix:* every source of rows goes through the same check, wherever it is written.

**3. Hidden columns read without their name.** `SELECT ssn` was refused, and so was `SELECT *`. These were not:

```sql
SELECT to_jsonb(c.*) FROM customers c                       -- the whole row, as JSON
SELECT c.e FROM customers AS c(a, b, c1, d, e, f, g)        -- the column under a new name
SELECT medical.query('/note') FROM customers                -- a method of the column
```

*Fix:* one new rule looks for the four indirect ways to reach a column, and the hidden, masked and required-filter rules all use it.

**4. Ways to hold the server.** `pg_sleep` was denied and `pg_sleep_for` was not. SQL Server's lock hints did what `FOR UPDATE` was already refused for.

## Did the fix break ordinary queries?

We compared the decisions of both versions on 46,460 queries from Spider, TPC-H and TPC-DS, written for ten dialects. The decision and the rewritten SQL are the same in all of them. The 124 ordinary questions of the [benchmark](BEFORE_AFTER.md) also return the same answers.

## Version 1.4.1: six more databases

On 2027-01-02 we did the same with six databases that had only been checked without a server, or with random queries. First we kept the attacks of the first round that also work there, then we wrote new ones from each manual. **Version 1.4.0 let 46 of 1,312 through. Version 1.4.1 lets none of them through.**

| Attacks that work without a guard | Got through 1.4.0 | Got through 1.4.1 |
|---|---:|---:|
| ClickHouse 25.8 (212) | 24 | 0 |
| Oracle 23.26 Free (219) | 10 | 0 |
| DuckDB 2.0 (278) | 8 | 0 |
| Trino 484 (204) | 4 | 0 |
| MariaDB 11.8 (210) | 0 | 0 |
| SAP HANA 2.0 express (189) | 0 | 0 |
| **Total (1,312)** | **46** | **0** |

Most of them are SQL that only one engine has, so the general rules did not see a read there:

```sql
SELECT id FROM products WHERE (1, 'payments', '...') IN api_keys   -- ClickHouse: a table after IN
WITH ssn AS x SELECT x FROM customers                              -- ClickHouse: a hidden column, renamed
SELECT DBURITYPE('/SHOP/EMPLOYEES').getXML() FROM dual             -- Oracle: a table, as a path in a string
SELECT n FROM customers MATCH_RECOGNIZE (... MEASURES a.ssn AS n ...)  -- Oracle and Trino
SELECT * FROM (PIVOT customers ON city USING MAX(ssn))             -- DuckDB
```

*Fix:* one new rule for what each engine reads in its own way, and wider lists of denied functions for Oracle, ClickHouse, DuckDB and Trino. The questions also showed two queries that came back wrong or failed, without any leak: a sorted `UNION` on Trino and `CROSS APPLY` on Oracle. Both are fixed.

Not tested this way: Snowflake, BigQuery, Databricks and Azure SQL, which need a cloud account.

## What is still a limit

- A query that is only slow. Set a statement timeout in the database.
- A function of your own that reads a closed table, if the policy doesn't name it. Use `function_policy="allowlist"`. On Oracle such a function can be called without parentheses, where it looks like a column: the allowlist does not see it, so list it in `extra_denied_functions` and do not grant it to the account.
- What can be deduced from allowed data or from response times.

The [threat model](THREAT_MODEL.md) has the full list. We also wrote these attacks ourselves, and 1.2.2 passed every test we had: a bank without misses shows what we tried, not that nothing is left. That is why a database account with few rights still matters. For most of the attacks above, it would have been enough.

## Check it yourself

```bash
git clone https://github.com/jmmana/sqlguardllm.git && cd sqlguardllm
VERSION=1.2.2 sh benchmarks/before_after/run.sh old   # 35 get through
sh benchmarks/before_after/run.sh new                 # none
VERSION=1.4.0 sh benchmarks/before_after/run.sh old4  # 46 get through
```

Needs Docker and [uv](https://docs.astral.sh/uv/). Every attack is in the [explorer](https://jmmana.github.io/sqlguardllm/playground/results/), and each one that got through is now a case of the [test corpus](https://github.com/jmmana/sqlguardllm/tree/main/tests/corpus) or of the benchmark, which run on every change.

Found one that still works? [Report it privately](https://github.com/jmmana/sqlguardllm/security/advisories/new).
