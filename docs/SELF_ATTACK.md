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

## What is still a limit

- A query that is only slow. Set a statement timeout in the database.
- A function of your own that reads a closed table, if the policy doesn't name it. Use `function_policy="allowlist"`.
- What can be deduced from allowed data or from response times.

The [threat model](THREAT_MODEL.md) has the full list. We also wrote these attacks ourselves, and 1.2.2 passed every test we had: a bank without misses shows what we tried, not that nothing is left. That is why a database account with few rights still matters. For most of the attacks above, it would have been enough.

## Check it yourself

```bash
git clone https://github.com/jmmana/sqlguardllm.git && cd sqlguardllm
VERSION=1.2.2 sh benchmarks/before_after/run.sh old   # 35 get through
sh benchmarks/before_after/run.sh new                 # none
```

Needs Docker and [uv](https://docs.astral.sh/uv/). Every attack is in the [explorer](https://jmmana.github.io/sqlguardllm/playground/results/), and each one that got through is now a case of the [test corpus](https://github.com/jmmana/sqlguardllm/tree/main/tests/corpus) or of the benchmark, which run on every change.

Found one that still works? [Report it privately](https://github.com/jmmana/sqlguardllm/security/advisories/new).
