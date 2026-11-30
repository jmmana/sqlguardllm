# Controlled writes

By default sqlguardllm rejects every write. A policy can opt in to narrow, single-table `INSERT`, `UPDATE` and `DELETE` through `Guard.check_write()`. `Guard.check()` is unchanged and still rejects every write, so read-only callers can never reach this path.

```python
from sqlguardllm import Guard, Policy, WritePolicy

policy = Policy(
    dialect="tsql",
    tables={"orders", "customers"},
    row_filters={"orders": "tenant_id = {user.tenant_id}"},
    writes=WritePolicy(
        tables={"orders": {"update": ["status", "notes"], "insert": True, "delete": False}},
        max_rows=50,
        require_where=True,
    ),
)
result = Guard(policy).check_write(
    "UPDATE orders SET status = 'cancelled' WHERE id = 42", {"user": {"tenant_id": 7}}
)
# result.sql: UPDATE orders SET status = 'cancelled' WHERE (id = 42) AND (tenant_id = 7)
```

## What `check_write()` enforces

- Exactly one statement: `INSERT ... VALUES`, `UPDATE` or `DELETE` on one plain table. `MERGE`, DDL, `UPDATE ... FROM`, CTEs, subqueries, `INSERT ... SELECT`, and any `OUTPUT`, `RETURNING`, `INTO`, `LIMIT` or `ORDER BY` supplied by the caller are `write_not_allowed`. Anything unknown is rejected, not ignored.
- The table must be in `writes.tables` with the operation enabled (`update` lists the columns, `insert` and `delete` are booleans, all off by default).
- `UPDATE` may only set the listed columns (`write_column_not_allowed`). `INSERT` needs an explicit column list. Hidden and masked columns can't be written, filtered on or referenced.
- `require_where` (default on): `UPDATE` and `DELETE` without `WHERE` are `missing_where`. A tautology such as `1 = 1` passes this syntactic check, so the real limits are `max_rows` and the row filter.
- Row filters are ANDed into `UPDATE` and `DELETE` as `(user predicate) AND (filter)`, so an `OR` can't escape. On `INSERT`, a filter made of `column = value` terms is enforced: a missing column is filled in, a different value is `write_not_allowed`. Other filters can't be enforced on `INSERT` and reject it.
- Denied functions are rejected as in reads. Missing or invalid context fails closed.
- `max_rows` bounds the rows an `INSERT` lists (`too_many_rows`). The rows an `UPDATE` or `DELETE` change are only known by running it: the execution layer must roll back when the count exceeds `max_rows`.
- `approval` is `"required"` by default. `"none"` is the only setting that skips the human check.

## Status

This release has the static layer: `WritePolicy`, `check_write()`, the violation codes and the JSON Schema. Not included yet (tracked in #170): the MCP tools `propose_write`, `apply_write` and `undo` with elicitation, the before-image ledger, the per-engine capture clauses (`OUTPUT deleted.*, inserted.*` on SQL Server with the `OUTPUT ... INTO @t` form for tables with triggers, `RETURNING OLD.*, NEW.*` on PostgreSQL 18, `SELECT ... FOR UPDATE` on earlier PostgreSQL and MySQL 8), engine tests and the undo demo.

Recommendations when the execution layer exists: use a separate database credential for writes, and treat the ledger as row data (restrictive file permissions, retention, purge).
