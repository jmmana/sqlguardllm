# Over-rejections: root causes (guard 1.1.0, SQLite policy, `_private_note` hidden)

Every over-rejection carries only `hidden_column`. All come from `check_columns` in
`src/sqlguardllm/rules/columns.py`. Filling `Policy.schema` from each database changes nothing
(identical counts below), so the schema run is not a fix. Regenerate the grouping with
`python -m research.drawerrr.public_sweep.diagnose`.

| cause | spider-dev | spider-train | bird-dev | guard verdict |
|---|---|---|---|---|
| `*` / `t.*` over a table with a hidden column | 3 | 62 | 0 | by design (see below) |
| bare identifier equal to a table name ("whole-row reference") | 2 | 55 | 2 | false positive on SQLite |
| total | 5 | 117 | 2 | |

## Cause 1: `*` over a hidden-column table (65 queries, by design)

`check_columns` (the `isinstance(projection, exp.Star)` branch) rejects `SELECT *` and `alias.*` whenever
the source has a hidden column, with detail `* over <table>`. `Policy.schema` is only used to expand `*`
for **masked** columns (docs: "over a table with masked columns"), not hidden ones. Same result with
`schema` filled. Hiding is stricter than masking: masking `_private_note` as `null` makes `SELECT * FROM t`
pass and return `SELECT t.a, NULL AS _private_note FROM t LIMIT 1000`. We did not run the sweep with
masking; it is a different policy.

## Cause 2: whole-row reference false positive (59 queries, guard false positive)

The last branch of the column loop in `check_columns`:

```python
elif name in visible:
    details.append(f"{name} (whole-row reference to {visible[name][0]})")
```

An unqualified column whose name equals a table or alias that has hidden columns is treated as a
PostgreSQL whole-row reference (`SELECT t FROM t` returns the row as a composite, including hidden
columns). SQLite has no whole-row references: there `t` resolves to a column named `t`, and
`SELECT t FROM t` without such a column fails with `no such column`. The rule is dialect-blind, so a legitimate query on a column named like its table
(`SELECT Orchestra FROM orchestra`, `SELECT zip_code FROM zip_code`, `COUNT(zip_code)`) is rejected.
Every one of the 59 gold queries executed on the restricted DB, so the column exists.
Giving `schema` does not help because this branch never consults it.

Minimal reproducer:

```python
from sqlguardllm import Guard, Policy
policy = Policy(dialect="sqlite", tables={"t"}, hidden_columns={"t._secret"},
                row_filters={"t": "tenant_id = {user.tenant_id}"},
                schema={"t": ["t", "_secret", "tenant_id"]})   # same result with schema=None
result = Guard(policy).check("SELECT t FROM t", {"user": {"tenant_id": 1}})
# actual:   result.ok is False, "t (whole-row reference to t) is a hidden column"
# expected: ok, because on SQLite `t` is the column t (CREATE TABLE t(t text, _secret text))
```

Examples: `SELECT Aircraft FROM aircraft WHERE Aircraft_ID NOT IN (SELECT Winning_Aircraft FROM MATCH)`
(Spider), `SELECT zip_code FROM zip_code WHERE type = 'PO Box' ...` (BIRD). Suggested fix (separate PR):
skip the whole-row branch for dialects without whole-row references, or when the table's known columns
(`schema`) contain that name. No change was made under `src/`.
