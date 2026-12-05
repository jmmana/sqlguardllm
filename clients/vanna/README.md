# vanna-sqlguardllm

A guarded SQL runner and `run_sql` tool for [Vanna](https://vanna.ai) 2.x agents, built on
[sqlguardllm](https://github.com/jmmana/sqlguardllm), a deterministic SQL firewall: the model
writes SQL, sqlguardllm checks and rewrites it against your policy, and only then does it run.

**Status: alpha.** Targets Vanna 2.0.x (`vanna>=2.0,<3`); the Vanna 0.x `VannaBase.run_sql`
API is not supported.

```bash
pip install --pre vanna-sqlguardllm
```

## Quick start

```python
from sqlguardllm import Guard, Policy
from vanna import ToolRegistry
from vanna.integrations.sqlite import SqliteRunner
from vanna_sqlguardllm import guarded_run_sql_tool

policy = Policy(
    dialect="sqlite",
    tables={"customers", "invoices"},
    hidden_columns={"customers.email"},
    row_filters={"invoices": "branch_id IN ({user.branches})"},
    max_rows=100,
)

tools = ToolRegistry()
tools.register_local_tool(
    guarded_run_sql_tool(SqliteRunner(database_path="sales.db"), Guard(policy)),
    access_groups=["user"],
)
```

`guarded_run_sql_tool` returns Vanna's own `RunSqlTool`. To build the tool yourself, wrap any
runner: `RunSqlTool(sql_runner=GuardedSqlRunner(runner, guard))`.

## Trusted context

Row-filter placeholders such as `{user.branches}` are filled from the context, which comes from
the application, never from the model. By default `user_context` uses the authenticated Vanna
user: `{user.id}` and every key of `User.metadata` (set by your `UserResolver`). Pass your own
`context_fn(tool_context) -> Mapping` as the third argument to change it.

## What the model sees

Only the rewritten SQL runs. A rejected query is returned as a failed tool result the model can
repair, for example:

```
Error executing query: Refused by the SQL firewall [hidden_column]: customers.email is a hidden
column. Rewrite the query and try again.
```

## Safety notes

- Keep the layers under the guard: connect with a **read-only database user** and set a
  statement timeout.
- The **context comes from the authenticated session**, never from the model.
- Vanna's other tools (visualization, Python, memory) are outside this package; register only
  the tools you trust.

More at https://github.com/jmmana/sqlguardllm.
