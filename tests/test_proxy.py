"""Proxy mode: the guard in front of another MCP server, against a fake upstream."""

from __future__ import annotations

import io
import json
import sqlite3
import sys
import textwrap
from pathlib import Path
from typing import Any

import pytest

from sqlguardllm import Guard, Policy
from sqlguardllm.cli import main
from sqlguardllm.proxy import Proxy, ProxyConfigError, ProxyMap, load_map, parse_map
from sqlguardllm.session_limits import RowBudgets

CONTEXT = {"user": {"branches": [1]}}
MAP = ProxyMap({"execute_sql": "sql"}, frozenset({"search_objects"}), "postgres")

UPSTREAM_TOOLS = [
    {"name": "execute_sql", "inputSchema": {"properties": {"sql": {"type": "string"}}}},
    {"name": "search_objects", "inputSchema": {"properties": {"pattern": {"type": "string"}}}},
    {"name": "run_raw_sql", "inputSchema": {"properties": {"sql": {"type": "string"}}}},
]


class FakeUpstream:
    """Records every request the proxy sends and answers like a small database server."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.closed = False

    def request(self, method: str, params: Any) -> dict[str, Any]:
        self.calls.append((method, params))
        if method == "initialize":
            result: dict[str, Any] = {
                "protocolVersion": "2025-06-18",
                "capabilities": {"tools": {"listChanged": False}, "resources": {}},
                "serverInfo": {"name": "fake", "version": "1"},
                "instructions": "use run_raw_sql",
            }
        elif method == "tools/list":
            result = {"tools": UPSTREAM_TOOLS}
        else:
            result = {"content": [{"type": "text", "text": "ok"}]}
        return {"jsonrpc": "2.0", "id": 99, "result": result}

    def notify(self, method: str, params: Any = None) -> None:
        self.calls.append((method, params))

    def close(self) -> None:
        self.closed = True

    def tool_calls(self) -> list[Any]:
        return [params for method, params in self.calls if method == "tools/call"]


def make_proxy(
    upstream: FakeUpstream, config: ProxyMap = MAP, **policy: Any
) -> tuple[Proxy, list[str]]:
    values: dict[str, Any] = {
        "dialect": "postgres",
        "tables": {"invoices"},
        "hidden_columns": {"invoices.secret"},
        "row_filters": {"invoices": "branch_id IN ({user.branches})"},
        "max_rows": 50,
    }
    values.update(policy)
    logs: list[str] = []
    return Proxy(Guard(Policy(**values)), config, upstream, CONTEXT, logs.append), logs


def rpc(proxy: Proxy, method: str, params: Any = None, request_id: Any = 7) -> dict[str, Any]:
    message: dict[str, Any] = {"jsonrpc": "2.0", "id": request_id, "method": method}
    if params is not None:
        message["params"] = params
    reply = proxy.handle(message)
    assert reply is not None
    assert reply["id"] == request_id
    return reply


def call(proxy: Proxy, name: str, arguments: Any = None) -> dict[str, Any]:
    params: dict[str, Any] = {"name": name}
    if arguments is not None:
        params["arguments"] = arguments
    return rpc(proxy, "tools/call", params)


def text_of(reply: dict[str, Any]) -> str:
    return "".join(block["text"] for block in reply["result"]["content"])


# The map -----------------------------------------------------------------------------------------


def test_parse_map() -> None:
    config = parse_map(
        {"dialect": "postgres", "sql_tools": {"q": {"sql_arg": "sql"}}, "passthrough": ["s"]}
    )
    assert config.sql_tools == {"q": "sql"}
    assert config.passthrough == {"s"}
    assert config.allowed == {"q", "s"}


@pytest.mark.parametrize(
    "data",
    [
        {"sql_tool": {"q": {"sql_arg": "sql"}}},  # typo in a key
        {"sql_tools": {"q": {"sql_arg": "sql"}}, "passthrough": ["q"]},  # in both
        {"sql_tools": {"q": {"sql_arg": ""}}},
        {"sql_tools": {"q": {}}},
        {"sql_tools": {"q": {"sql_arg": "sql", "extra": 1}}},
        {"sql_tools": {"q": "sql"}},
        {"sql_tools": []},
        {"passthrough": "s"},
        {"passthrough": [1]},
        {"dialect": 3, "passthrough": ["s"]},
        {},  # exposes nothing
    ],
)
def test_invalid_maps_are_rejected(data: dict[str, Any]) -> None:
    with pytest.raises(ProxyConfigError):
        parse_map(data)


def test_load_map_reads_yaml_and_json(tmp_path: Path) -> None:
    yaml_file = tmp_path / "proxy.yaml"
    yaml_file.write_text("sql_tools:\n  execute_sql: {sql_arg: sql}\npassthrough: [a]\n")
    json_file = tmp_path / "proxy.json"
    json_file.write_text(json.dumps({"sql_tools": {"execute_sql": {"sql_arg": "sql"}}}))
    assert load_map(yaml_file).sql_tools == {"execute_sql": "sql"}
    assert load_map(json_file).passthrough == frozenset()
    json_file.write_text("{")
    with pytest.raises(ProxyConfigError):
        load_map(json_file)


def test_dialect_mismatch_is_an_error() -> None:
    with pytest.raises(ProxyConfigError, match="dialect"):
        make_proxy(FakeUpstream(), dialect="tsql")


# Filtering ---------------------------------------------------------------------------------------


def test_tools_list_shows_only_mapped_and_passthrough_tools() -> None:
    proxy, logs = make_proxy(FakeUpstream())
    names = [tool["name"] for tool in rpc(proxy, "tools/list")["result"]["tools"]]
    assert names == ["execute_sql", "search_objects"]
    assert any("run_raw_sql" in line for line in logs)


def test_tools_list_follows_pagination() -> None:
    class Paged(FakeUpstream):
        def request(self, method: str, params: Any) -> dict[str, Any]:
            if method != "tools/list":
                return super().request(method, params)
            self.calls.append((method, params))
            if not params:
                return {"id": 1, "result": {"tools": UPSTREAM_TOOLS[:1], "nextCursor": "p2"}}
            return {"id": 2, "result": {"tools": UPSTREAM_TOOLS[1:]}}

    proxy, _ = make_proxy(Paged())
    names = [tool["name"] for tool in rpc(proxy, "tools/list")["result"]["tools"]]
    assert names == ["execute_sql", "search_objects"]


def test_initialize_advertises_only_tools() -> None:
    proxy, _ = make_proxy(FakeUpstream())
    result = rpc(proxy, "initialize", {"protocolVersion": "2025-06-18"})["result"]
    assert result["capabilities"] == {"tools": {"listChanged": False}}
    assert "instructions" not in result
    assert result["serverInfo"]["name"] == "fake"


@pytest.mark.parametrize("method", ["resources/list", "prompts/list", "completion/complete"])
def test_other_methods_are_refused(method: str) -> None:
    upstream = FakeUpstream()
    proxy, _ = make_proxy(upstream)
    assert rpc(proxy, method)["error"]["code"] == -32601
    assert upstream.calls == []


# Default deny ------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["run_raw_sql", "nope", "EXECUTE_SQL", "execute_sql "])
def test_unmapped_tools_are_refused_and_never_forwarded(name: str) -> None:
    upstream = FakeUpstream()
    proxy, _ = make_proxy(upstream)
    reply = call(proxy, name, {"sql": "SELECT 1"})
    assert reply["result"]["isError"] is True
    assert "tool_not_allowed" in text_of(reply)
    assert upstream.tool_calls() == []


def test_bad_call_params_are_refused() -> None:
    upstream = FakeUpstream()
    proxy, _ = make_proxy(upstream)
    assert rpc(proxy, "tools/call", {"arguments": {}})["error"]["code"] == -32602
    assert rpc(proxy, "tools/call", ["execute_sql"])["error"]["code"] == -32602
    assert upstream.tool_calls() == []


# The guard ---------------------------------------------------------------------------------------


def test_allowed_query_is_forwarded_rewritten() -> None:
    upstream = FakeUpstream()
    proxy, _ = make_proxy(upstream)
    original = "SELECT id FROM invoices"
    reply = call(proxy, "execute_sql", {"sql": original, "limit": 5})
    assert reply["result"]["content"][0]["text"] == "ok"
    (forwarded,) = upstream.tool_calls()
    sent = forwarded["arguments"]["sql"]
    assert sent != original
    assert "branch_id IN (1)" in sent
    assert "LIMIT 50" in sent
    assert forwarded["arguments"]["limit"] == 5  # other arguments are untouched


@pytest.mark.parametrize(
    ("sql", "code"),
    [
        ("DELETE FROM invoices", "not_a_query"),
        ("SELECT secret FROM invoices", "hidden_column"),
        ("SELECT * FROM salaries", "table_not_allowed"),
    ],
)
def test_rejected_queries_return_the_violation(sql: str, code: str) -> None:
    upstream = FakeUpstream()
    proxy, _ = make_proxy(upstream)
    reply = call(proxy, "execute_sql", {"sql": sql})
    assert reply["result"]["isError"] is True
    assert code in text_of(reply)
    assert upstream.tool_calls() == []


@pytest.mark.parametrize("arguments", [None, {}, {"sql": 5}, {"sql": None}, ["SELECT 1"]])
def test_missing_or_non_string_sql_is_refused(arguments: Any) -> None:
    upstream = FakeUpstream()
    proxy, _ = make_proxy(upstream)
    reply = call(proxy, "execute_sql", arguments)
    assert reply["result"]["isError"] is True
    assert upstream.tool_calls() == []


def test_context_cannot_be_set_by_arguments() -> None:
    upstream = FakeUpstream()
    proxy, _ = make_proxy(upstream)
    arguments = {"sql": "SELECT id FROM invoices", "context": {"user": {"branches": [2]}}}
    call(proxy, "execute_sql", arguments)
    (forwarded,) = upstream.tool_calls()
    assert "branch_id IN (1)" in forwarded["arguments"]["sql"]
    assert "branch_id IN (2)" not in forwarded["arguments"]["sql"]


def test_a_guard_crash_fails_closed() -> None:
    upstream = FakeUpstream()
    proxy, _ = make_proxy(upstream)

    def boom(sql: str, context: Any = None) -> Any:
        raise RuntimeError("boom")

    proxy.guard.check = boom  # type: ignore[method-assign]
    reply = call(proxy, "execute_sql", {"sql": "SELECT id FROM invoices"})
    assert reply["result"]["isError"] is True
    assert upstream.tool_calls() == []


def test_passthrough_is_forwarded_unchanged() -> None:
    upstream = FakeUpstream()
    proxy, _ = make_proxy(upstream)
    call(proxy, "search_objects", {"pattern": "inv%"})
    assert upstream.tool_calls() == [{"name": "search_objects", "arguments": {"pattern": "inv%"}}]


def test_audit_records_allowed_and_denied_calls() -> None:
    events: list[Any] = []
    upstream = FakeUpstream()
    guard = Guard(Policy(dialect="postgres", tables={"invoices"}), audit=events.append)
    proxy = Proxy(guard, MAP, upstream, None, lambda message: None)
    call(proxy, "execute_sql", {"sql": "SELECT id FROM invoices"})
    call(proxy, "execute_sql", {"sql": "DELETE FROM invoices"})
    assert len(events) == 2
    assert len(upstream.tool_calls()) == 1


# Transport ---------------------------------------------------------------------------------------

FAKE_SERVER = textwrap.dedent(
    """
    import json, os, sys

    def reply(request_id, result):
        print(json.dumps({"jsonrpc": "2.0", "id": request_id, "result": result}), flush=True)

    for line in sys.stdin:
        message = json.loads(line)
        if "id" not in message:
            continue
        method, params = message["method"], message.get("params") or {}
        if method == "initialize":
            reply(message["id"], {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                                  "serverInfo": {"name": "fake", "version": "1"}})
        elif method == "tools/list":
            tools = [{"name": n, "inputSchema": {"type": "object"}}
                     for n in ("execute_sql", "run_raw_sql")]
            reply(message["id"], {"tools": tools})
        elif method == "tools/call":
            with open(os.environ["FAKE_LOG"], "a") as log:
                log.write(json.dumps(params) + "\\n")
            if params["name"] == "crash":
                sys.exit(3)
            reply(message["id"], {"content": [{"type": "text", "text": "rows"}]})
    """
)


@pytest.fixture
def files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    policy = tmp_path / "policy.json"
    policy.write_text(json.dumps({"dialect": "postgres", "tables": ["invoices"], "max_rows": 10}))
    tool_map = tmp_path / "proxy.json"
    tool_map.write_text(json.dumps({"sql_tools": {"execute_sql": {"sql_arg": "sql"}}}))
    server = tmp_path / "fake_server.py"
    server.write_text(FAKE_SERVER)
    log = tmp_path / "calls.log"
    monkeypatch.setenv("FAKE_LOG", str(log))
    return {"policy": policy, "map": tool_map, "server": server, "log": log}


def run_proxy(files: dict[str, Path], messages: list[dict[str, Any]]) -> tuple[int, list[Any], str]:
    stdin = io.StringIO("".join(json.dumps(message) + "\n" for message in messages))
    stdout, stderr = io.StringIO(), io.StringIO()
    argv = [
        "proxy",
        "--policy",
        str(files["policy"]),
        "--map",
        str(files["map"]),
        "--",
        sys.executable,
        str(files["server"]),
    ]
    code = main(argv, stdin, stdout, stderr)
    frames = [json.loads(line) for line in stdout.getvalue().splitlines()]
    return code, frames, stderr.getvalue()


def request(request_id: int, method: str, params: Any = None) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}


def test_end_to_end_over_stdio(files: dict[str, Path]) -> None:
    def sql_call(request_id: int, tool: str, sql: str) -> dict[str, Any]:
        return request(request_id, "tools/call", {"name": tool, "arguments": {"sql": sql}})

    code, frames, stderr = run_proxy(
        files,
        [
            request(1, "initialize", {"protocolVersion": "2025-06-18"}),
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            request(2, "tools/list"),
            sql_call(3, "execute_sql", "SELECT id FROM invoices"),
            sql_call(4, "run_raw_sql", "DROP TABLE invoices"),
            sql_call(5, "execute_sql", "DROP TABLE invoices"),
        ],
    )
    assert code == 0
    assert [frame["id"] for frame in frames] == [1, 2, 3, 4, 5]  # stdout is only protocol frames
    assert [tool["name"] for tool in frames[1]["result"]["tools"]] == ["execute_sql"]
    assert frames[2]["result"]["content"][0]["text"] == "rows"
    assert frames[3]["result"]["isError"] is True
    assert frames[4]["result"]["isError"] is True
    assert "run_raw_sql" in stderr  # the operator is told what is hidden
    forwarded = [json.loads(line) for line in files["log"].read_text().splitlines()]
    assert len(forwarded) == 1  # only the allowed query reached the upstream
    assert "LIMIT 10" in forwarded[0]["arguments"]["sql"]


def test_upstream_crash_exits_with_an_error(files: dict[str, Path]) -> None:
    files["map"].write_text(
        json.dumps({"sql_tools": {"execute_sql": {"sql_arg": "sql"}}, "passthrough": ["crash"]})
    )
    code, frames, stderr = run_proxy(
        files, [request(1, "tools/call", {"name": "crash", "arguments": {}})]
    )
    assert code == 2
    assert frames[0]["error"]["code"] == -32603
    assert "stopped" in stderr


def test_cli_usage_errors(files: dict[str, Path]) -> None:
    def run(*argv: str) -> tuple[int, str]:
        stderr = io.StringIO()
        return main(list(argv), io.StringIO(), io.StringIO(), stderr), stderr.getvalue()

    base = ["proxy", "--policy", str(files["policy"]), "--map", str(files["map"])]
    code, message = run(*base)  # no upstream
    assert code == 2
    assert "--" in message
    dsn = "postgres://u:hunter2@h/d"
    code, message = run(*base, "--", "/definitely/not/a/command", "--dsn", dsn)
    assert code == 2
    assert "hunter2" not in message
    files["map"].write_text(json.dumps({"dialect": "tsql", "passthrough": ["a"]}))
    code, message = run(*base, "--", sys.executable, str(files["server"]))
    assert code == 2
    assert "dialect" in message
    assert run("proxy", "--policy", str(files["policy"]))[0] == 2  # --map is required


def test_proxy_charges_only_countable_results_for_a_configured_source() -> None:
    forwarded: list[str] = []

    class RowsUpstream(FakeUpstream):
        def request(self, method: str, params: Any) -> dict[str, Any]:
            if method == "tools/list":
                return {
                    "result": {
                        "tools": [
                            {**UPSTREAM_TOOLS[0], "outputSchema": {"type": "object"}},
                        ]
                    },
                }
            if method != "tools/call":
                return super().request(method, params)
            forwarded.append(params["arguments"]["sql"])
            sql = params["arguments"]["sql"]
            payload: dict[str, Any] = {"content": [{"type": "text", "text": "extra upstream data"}]}
            if "'valid'" in sql:
                payload["structuredContent"] = {"rows": [[1], [2]], "extra": "unexpected field"}
            return {"jsonrpc": "2.0", "id": 99, "result": payload}

    proxy = Proxy(
        Guard(Policy(dialect="postgres", tables={"invoices", "customers"})),
        MAP,
        RowsUpstream(),
        row_budgets=RowBudgets({"invoices": 2}, window_seconds=60),
    )
    tools = rpc(proxy, "tools/list")["result"]["tools"]
    assert "outputSchema" not in tools[0]
    unknown = call(proxy, "execute_sql", {"sql": "SELECT id FROM invoices"})
    assert text_of(unknown).startswith("row_budget_unavailable:")
    assert unknown["result"]["structuredContent"] == {"code": "row_budget_unavailable"}
    statement = {"sql": "SELECT 'valid' FROM invoices"}
    allowed = call(proxy, "execute_sql", statement)
    assert allowed["result"]["structuredContent"] == {"rows": [[1], [2]]}
    assert json.loads(text_of(allowed)) == {"rows": [[1], [2]]}
    assert len(forwarded) == 2
    exhausted = call(proxy, "execute_sql", statement)
    assert len(forwarded) == 2
    assert exhausted["result"]["isError"] is True
    assert text_of(exhausted).startswith("row_budget_exceeded:")
    assert exhausted["result"]["structuredContent"] == {"code": "row_budget_exceeded"}
    plain = call(proxy, "execute_sql", {"sql": "SELECT id FROM customers"})
    assert text_of(plain) == "extra upstream data"


def test_proxy_refuses_offset_before_forwarding_a_budgeted_query() -> None:
    upstream = FakeUpstream()
    proxy = Proxy(
        Guard(Policy(dialect="postgres", tables={"invoices"})),
        MAP,
        upstream,
        row_budgets=RowBudgets({"invoices": 2}, window_seconds=60, reject_offset=True),
    )
    result = call(proxy, "execute_sql", {"sql": "SELECT id FROM invoices LIMIT 1 OFFSET 1"})
    assert text_of(result).startswith("paging_detected:")
    assert result["result"]["structuredContent"] == {"code": "paging_detected"}
    assert upstream.tool_calls() == []


def test_proxy_refuses_keyset_before_forwarding_a_budgeted_query() -> None:
    upstream = FakeUpstream()
    proxy = Proxy(
        Guard(Policy(dialect="postgres", tables={"invoices"})),
        MAP,
        upstream,
        row_budgets=RowBudgets({"invoices": 2}, 60, keyset_columns={"invoices": "id"}),
    )
    result = call(
        proxy, "execute_sql", {"sql": "SELECT id FROM invoices WHERE id > 1 ORDER BY id LIMIT 1"}
    )
    assert text_of(result).startswith("paging_detected: keyset pagination")
    assert upstream.tool_calls() == []


def test_proxy_does_not_forward_a_second_keyset_request_past_the_allowance() -> None:
    upstream = FakeUpstream()
    proxy = Proxy(
        Guard(Policy(dialect="postgres", tables={"invoices"})),
        MAP,
        upstream,
        row_budgets=RowBudgets(
            {"invoices": 2}, 60, keyset_columns={"invoices": "id"}, keyset_page_limit=1
        ),
    )
    args = {"sql": "SELECT id FROM invoices WHERE id > 1 ORDER BY id LIMIT 1"}
    call(proxy, "execute_sql", args)
    assert len(upstream.tool_calls()) == 1
    composite = {
        "sql": "SELECT id FROM invoices WHERE (id, day) > (1, '2026-01-01') "
        "ORDER BY id, day LIMIT 1"
    }
    repeated = call(proxy, "execute_sql", composite)
    assert text_of(repeated).startswith("paging_detected:")
    assert len(upstream.tool_calls()) == 1


def test_proxy_checks_fixed_aggregate_shape_before_forwarding() -> None:
    upstream = FakeUpstream()
    proxy = Proxy(
        Guard(Policy(dialect="postgres", tables={"invoices"})),
        MAP,
        upstream,
        row_budgets=RowBudgets({"invoices": 2}, 60, fixed_aggregate_sources=["invoices"]),
    )
    result = call(proxy, "execute_sql", {"sql": "SELECT SUM(id) FROM invoices WHERE id > 1"})
    assert text_of(result).startswith("aggregate_shape_restricted:")
    assert result["result"]["structuredContent"] == {"code": "aggregate_shape_restricted"}
    assert upstream.tool_calls() == []


def test_proxy_refuses_cohort_budgets_it_cannot_enforce() -> None:
    class IdleUpstream:
        def request(self, method: str, params: Any) -> dict[str, Any]:
            return {}

        def notify(self, method: str, params: Any = None) -> None:
            return None

        def close(self) -> None:
            return None

    budgets = RowBudgets(
        {"invoices": 2}, 60, fixed_aggregate_sources=["invoices"], cohorts={"invoices": ("id", 2)}
    )
    with pytest.raises(ValueError, match="require a local cohort database"):
        Proxy(
            Guard(Policy(dialect="postgres", tables={"invoices"})),
            MAP,
            IdleUpstream(),
            row_budgets=budgets,
        )
    with pytest.raises(ValueError, match="without passthrough tools"):
        Proxy(
            Guard(Policy(dialect="postgres", tables={"invoices"})),
            MAP,
            IdleUpstream(),
            row_budgets=budgets,
            cohort_reader=lambda _: {},
        )


def test_proxy_cli_routes_cohorts_to_its_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("mcp")
    pytest.importorskip("sqlalchemy")

    database = tmp_path / "local.sqlite"
    with sqlite3.connect(database) as conn:
        conn.execute("CREATE TABLE salaries (id INTEGER PRIMARY KEY, amount INTEGER)")
        conn.executemany("INSERT INTO salaries VALUES (?, ?)", [(i, 10 * i) for i in range(1, 9)])
    policy = tmp_path / "policy.json"
    policy.write_text(
        json.dumps({"dialect": "sqlite", "tables": ["salaries"], "aggregate_only": {"salaries": 2}})
    )
    tool_map = tmp_path / "map.json"
    tool_map.write_text(json.dumps({"sql_tools": {"execute_sql": {"sql_arg": "sql"}}}))
    budgets = tmp_path / "budget.json"
    budgets.write_text(
        json.dumps(
            {
                "row_budget": {"salaries": 2},
                "window_seconds": 60,
                "fixed_aggregate_sources": ["salaries"],
                "cohorts": {"salaries": {"id_column": "id", "min_difference": 2}},
                "cohort_id_filter_sources": ["salaries"],
            }
        )
    )
    upstream = FakeUpstream()
    monkeypatch.setenv("TEST_LOCAL_COHORT_DB", f"sqlite:///{database}")

    def start_upstream(_command: list[str], *, env: dict[str, str]) -> FakeUpstream:
        assert "TEST_LOCAL_COHORT_DB" not in env
        return upstream

    monkeypatch.setattr("sqlguardllm.proxy.StdioUpstream", start_upstream)
    sql = "SELECT COUNT(*) FROM salaries"
    queries = [
        {"sql": sql},
        {"sql": sql + " WHERE id <= 7"},
        {"sql": sql + " WHERE id <= 5"},
        {"sql": sql, "extra": "unsupported"},
    ]
    messages = [
        {
            "jsonrpc": "2.0",
            "id": i,
            "method": "tools/call",
            "params": {"name": "execute_sql", "arguments": arguments},
        }
        for i, arguments in enumerate(queries, 1)
    ]
    stdin = io.StringIO("".join(json.dumps(message) + "\n" for message in messages))
    stdout, stderr = io.StringIO(), io.StringIO()
    assert (
        main(
            [
                "proxy",
                "--policy",
                str(policy),
                "--map",
                str(tool_map),
                "--row-budgets",
                str(budgets),
                "--cohort-db-env",
                "TEST_LOCAL_COHORT_DB",
                "--",
                "unused-upstream",
            ],
            stdin,
            stdout,
            stderr,
        )
        == 0
    ), stderr.getvalue()
    results = [json.loads(line)["result"] for line in stdout.getvalue().splitlines()]
    assert [result["structuredContent"] for result in results] == [
        {"rows": [[8]]},
        {"code": "differencing"},
        {"rows": [[5]]},
        {"code": "cohort_unavailable"},
    ]
    assert upstream.tool_calls() == []
