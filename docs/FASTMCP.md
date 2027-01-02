# Protect a FastMCP server

*Español: [es/FASTMCP.md](es/FASTMCP.md)*

Is your database MCP server built with [FastMCP](https://gofastmcp.com)? Add the guard as middleware. Every query is checked before the tool runs, and the tool receives the rewritten one. Experimental.

```bash
pip install "sqlguardllm[fastmcp]"
```

## In your own server

```python
from fastmcp import FastMCP
from sqlguardllm import Guard, Policy
from sqlguardllm.fastmcp import SqlGuardMiddleware

mcp = FastMCP("sales")
guard = Guard(Policy.from_file("policy.yaml"))
mcp.add_middleware(SqlGuardMiddleware(guard, {"run_query": "query"}))
```

`{"run_query": "query"}` is the tool that runs SQL and the argument that holds it. Name every tool that runs SQL.

**Row filters per user.** Pass `context`, as values or as a function that runs on each call:

```python
from fastmcp.server.dependencies import get_access_token

def who() -> dict[str, object]:
    token = get_access_token()
    return {"company": token.claims["company"]} if token else {}

mcp.add_middleware(SqlGuardMiddleware(guard, {"run_query": "query"}, context=who))
```

Without the value that a filter needs, the query is refused.

## In a server you did not write

Some servers load middleware by the name of a module. Then there is no code to write. With [mcp-clickhouse](https://github.com/ClickHouse/mcp-clickhouse#custom-middleware):

```yaml
# map.yaml
dialect: clickhouse
sql_tools:
  run_query: {sql_arg: query}
```

```json
{
  "mcpServers": {
    "clickhouse": {
      "command": "uvx",
      "args": ["--with", "sqlguardllm[fastmcp]", "mcp-clickhouse"],
      "env": {
        "MCP_MIDDLEWARE_MODULE": "sqlguardllm.fastmcp",
        "SQLGUARD_POLICY": "/path/to/policy.yaml",
        "SQLGUARD_MAP": "/path/to/map.yaml",
        "SQLGUARD_CONTEXT": "{\"company\": 1}"
      }
    }
  }
}
```

Add the `CLICKHOUSE_*` variables of your server too. If a file is missing or not valid, the server does not start.

Checked with mcp-clickhouse 0.10.0 on a real ClickHouse, and repeated in CI: a total only adds the rows of the company, and a hidden column, a system table and a `DROP` are refused.

For a server that is not built with FastMCP, use the [proxy](PROXY.md), which takes the same map.

## What is closed

| What | Result |
|---|---|
| A tool in `sql_tools` | Runs with the rewritten query, or is refused with the reason. |
| A tool in `allow` (`passthrough` in the map) | Runs untouched. A call with text in an argument called `sql`, `query`, `statement`, `command` or `script` is refused. |
| Any other tool | Hidden and refused. |
| Resources and prompts | Hidden and refused: they could read the database without a query to check. |
| Errors of a guarded tool | Arrive without the values of the rows. |

## Limits

- **Only the named argument is checked.** The others reach the tool as they came.
- **Tools in `allow` are not filtered.** One that lists tables also shows those that the policy hides.
- Policies with `sensitive_tables` or `untrusted_columns` are refused: only [`sqlguardllm mcp`](MCP.md) follows what a session has read.
- Connect the server with a read-only user. The guard is a second layer.
