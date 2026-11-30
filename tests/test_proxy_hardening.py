"""Proxy hardening: hostile upstream output, SQL-like passthrough tools, logging, map types."""

from __future__ import annotations

import io
import json
import subprocess
import sys
import textwrap
import time
from pathlib import Path
from typing import Any

import pytest

from sqlguardllm import Guard, Policy
from sqlguardllm.proxy import (
    Proxy,
    ProxyConfigError,
    ProxyMap,
    StdioUpstream,
    UpstreamClosed,
    parse_map,
)

MAP = ProxyMap({"execute_sql": "sql"}, frozenset({"search_objects"}), "postgres")
SECRET_SQL = "SELECT ssn_marker_91 FROM invoices"

EXECUTE_SQL_TOOL = {
    "name": "execute_sql",
    "inputSchema": {"properties": {"sql": {"type": "string"}}},
}
SEARCH_TOOL = {
    "name": "search_objects",
    "inputSchema": {"properties": {"pattern": {"type": "string"}}},
}


class FakeUpstream:
    """Records every request and answers ``tools/list`` with whatever it was given."""

    def __init__(self, tools: Any = None) -> None:
        self.tools: Any = [EXECUTE_SQL_TOOL, SEARCH_TOOL] if tools is None else tools
        self.calls: list[tuple[str, Any]] = []
        self.closed = False

    def request(self, method: str, params: Any) -> dict[str, Any]:
        self.calls.append((method, params))
        if method == "tools/list":
            result: dict[str, Any] = {"tools": self.tools}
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
    upstream: FakeUpstream, config: ProxyMap = MAP, *, strict: bool = False
) -> tuple[Proxy, list[str]]:
    logs: list[str] = []
    guard = Guard(Policy(dialect="postgres", tables={"invoices"}, max_rows=50))
    return Proxy(guard, config, upstream, None, logs.append, strict=strict), logs


def rpc(proxy: Proxy, method: str, params: Any = None, request_id: Any = 7) -> dict[str, Any]:
    message: dict[str, Any] = {"jsonrpc": "2.0", "id": request_id, "method": method}
    if params is not None:
        message["params"] = params
    reply = proxy.handle(message)
    assert reply is not None
    return reply


def call(proxy: Proxy, name: str, arguments: Any = None) -> dict[str, Any]:
    params: dict[str, Any] = {"name": name}
    if arguments is not None:
        params["arguments"] = arguments
    return rpc(proxy, "tools/call", params)


def listed(proxy: Proxy) -> list[str]:
    return [tool["name"] for tool in rpc(proxy, "tools/list")["result"]["tools"]]


# A dead or stalled reader never hangs the proxy --------------------------------------------------

NOISY_SERVER = r"""
import json, sys

sys.stdout.buffer.write(b"caf\xe9 \xff\xfe not json\n")
sys.stdout.buffer.flush()
for line in sys.stdin:
    message = json.loads(line)
    out = json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": {"ok": True}})
    sys.stdout.buffer.write(out.encode() + b"\n")
    sys.stdout.buffer.flush()
"""

SILENT_SERVER = r"""
import sys

sys.stdout.buffer.write(b"caf\xe9 \xff\xfe not json\n")
sys.stdout.buffer.flush()
sys.stdin.read()
"""


def test_non_utf8_output_from_the_upstream_is_tolerated(tmp_path: Path) -> None:
    script = tmp_path / "noisy.py"
    script.write_text(textwrap.dedent(NOISY_SERVER))
    upstream = StdioUpstream([sys.executable, str(script)], timeout=20.0)
    try:
        assert upstream.request("ping", None)["result"] == {"ok": True}
    finally:
        upstream.close()


def test_a_stalled_upstream_times_out_instead_of_hanging(tmp_path: Path) -> None:
    script = tmp_path / "silent.py"
    script.write_text(textwrap.dedent(SILENT_SERVER))
    upstream = StdioUpstream([sys.executable, str(script)], timeout=1.0)
    try:
        started = time.monotonic()
        with pytest.raises(UpstreamClosed):
            upstream.request("ping", None)
        assert time.monotonic() - started < 15
    finally:
        upstream.close()


class _BrokenStdout:
    def __iter__(self) -> _BrokenStdout:
        return self

    def __next__(self) -> str:
        raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")


class _FakeProc:
    def __init__(self) -> None:
        self.stdin = io.StringIO()
        self.stdout = _BrokenStdout()

    def wait(self, timeout: float | None = None) -> int:
        return 0

    def kill(self) -> None:
        pass


def test_a_dead_reader_thread_unblocks_the_request(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: _FakeProc())
    upstream = StdioUpstream(["irrelevant"], timeout=30.0)
    started = time.monotonic()
    with pytest.raises(UpstreamClosed):
        upstream.request("ping", None)
    assert time.monotonic() - started < 10  # woken by the sentinel, not by the 30 s timeout
    with pytest.raises(UpstreamClosed):  # and later requests fail fast too
        upstream.request("ping", None)
    upstream.close()


# Malformed tools/list from the upstream ----------------------------------------------------------


def test_non_string_tool_names_are_ignored() -> None:
    tools = [
        {"name": ["execute_sql"]},
        {"name": {"a": 1}},
        {"name": None},
        {"name": 5},
        "junk",
        EXECUTE_SQL_TOOL,
        {"name": ["search_objects"]},
    ]
    proxy, logs = make_proxy(FakeUpstream(tools))
    assert listed(proxy) == ["execute_sql"]
    assert any("ignored" in line for line in logs)


@pytest.mark.parametrize("tools", ["oops", {"name": "execute_sql"}, 5, None])
def test_a_tools_field_that_is_not_a_list_shows_nothing(tools: Any) -> None:
    upstream = FakeUpstream()
    upstream.tools = tools
    proxy, _ = make_proxy(upstream)
    assert listed(proxy) == []


# Passthrough tools that look like they take SQL --------------------------------------------------


def sql_like_tool(argument: str, schema: dict[str, Any] | None = None) -> dict[str, Any]:
    spec = schema if schema is not None else {"type": "string"}
    return {"name": "run_query", "inputSchema": {"properties": {argument: spec}}}


RISKY_MAP = ProxyMap({"execute_sql": "sql"}, frozenset({"run_query"}), "postgres")


@pytest.mark.parametrize("argument", ["sql", "query", "statement", "command", "script", "SQL"])
def test_a_passthrough_tool_with_an_sql_like_argument_warns(argument: str) -> None:
    proxy, logs = make_proxy(FakeUpstream([EXECUTE_SQL_TOOL, sql_like_tool(argument)]), RISKY_MAP)
    assert listed(proxy) == ["execute_sql", "run_query"]  # warning, not a refusal
    warning = [line for line in logs if "WARNING" in line]
    assert len(warning) == 1
    assert "run_query" in warning[0]
    assert repr(argument) in warning[0]
    listed(proxy)
    assert len([line for line in logs if "WARNING" in line]) == 1  # once per tool


@pytest.mark.parametrize(
    "tool",
    [
        sql_like_tool("query", {"type": "integer"}),  # explicitly not a string
        sql_like_tool("pattern"),  # not an SQL-like name
        sql_like_tool("query_id"),
        {"name": "run_query"},  # no schema to inspect
    ],
)
def test_other_passthrough_tools_do_not_warn(tool: dict[str, Any]) -> None:
    proxy, logs = make_proxy(FakeUpstream([EXECUTE_SQL_TOOL, tool]), RISKY_MAP, strict=True)
    assert listed(proxy) == ["execute_sql", "run_query"]
    assert not any("WARNING" in line for line in logs)


def test_the_sql_like_check_does_not_apply_to_guarded_tools() -> None:
    proxy, logs = make_proxy(FakeUpstream([EXECUTE_SQL_TOOL]), strict=True)
    assert listed(proxy) == ["execute_sql"]
    assert not any("WARNING" in line for line in logs)


def test_strict_refuses_an_sql_like_passthrough_tool() -> None:
    upstream = FakeUpstream([EXECUTE_SQL_TOOL, sql_like_tool("query")])
    proxy, _ = make_proxy(upstream, RISKY_MAP, strict=True)
    with pytest.raises(ProxyConfigError, match="run_query"):
        rpc(proxy, "tools/list")


def test_strict_can_come_from_the_map() -> None:
    config = parse_map(
        {"sql_tools": {"execute_sql": {"sql_arg": "sql"}}, "passthrough": ["run_query"]}
        | {"strict": True}
    )
    assert config.strict is True
    proxy, _ = make_proxy(FakeUpstream([sql_like_tool("sql")]), config)
    with pytest.raises(ProxyConfigError):
        rpc(proxy, "tools/list")


def test_strict_verifies_before_the_first_passthrough_call() -> None:
    upstream = FakeUpstream([EXECUTE_SQL_TOOL, sql_like_tool("query")])
    proxy, _ = make_proxy(upstream, RISKY_MAP, strict=True)
    with pytest.raises(ProxyConfigError):
        call(proxy, "run_query", {"query": "DROP TABLE invoices"})  # no tools/list first
    assert upstream.tool_calls() == []


def test_strict_allows_a_clean_passthrough_call_without_listing_first() -> None:
    upstream = FakeUpstream()
    proxy, _ = make_proxy(upstream, strict=True)
    reply = call(proxy, "search_objects", {"pattern": "inv%"})
    assert reply["result"]["content"][0]["text"] == "ok"
    assert len(upstream.tool_calls()) == 1


def test_serve_exits_with_an_error_when_strict_refuses() -> None:
    upstream = FakeUpstream([EXECUTE_SQL_TOOL, sql_like_tool("query")])
    proxy, logs = make_proxy(upstream, RISKY_MAP, strict=True)
    stdin = io.StringIO(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}) + "\n")
    stdout = io.StringIO()
    assert proxy.serve(stdin, stdout) == 2
    (frame,) = [json.loads(line) for line in stdout.getvalue().splitlines()]
    assert frame["id"] == 1
    assert "error" in frame
    assert "result" not in frame  # no tool was ever shown
    assert upstream.closed
    assert any("refusing to start" in line and "run_query" in line for line in logs)


# Refused and passthrough calls are logged, never with SQL ----------------------------------------


def joined(logs: list[str]) -> str:
    return "\n".join(logs)


def test_an_unmapped_tool_call_is_logged_without_sql() -> None:
    upstream = FakeUpstream()
    proxy, logs = make_proxy(upstream)
    call(proxy, "run_raw_sql", {"sql": SECRET_SQL})
    assert "run_raw_sql" in joined(logs)
    assert "not in the map" in joined(logs)
    assert "ssn_marker_91" not in joined(logs)
    assert upstream.tool_calls() == []


@pytest.mark.parametrize(
    "arguments",
    [["ssn_marker_91"], {"sql": 5, "other": SECRET_SQL}, {"other": SECRET_SQL}],
)
def test_invalid_arguments_are_logged_without_sql(arguments: Any) -> None:
    upstream = FakeUpstream()
    proxy, logs = make_proxy(upstream)
    reply = call(proxy, "execute_sql", arguments)
    assert reply["result"]["isError"] is True
    assert "invalid_arguments" in joined(logs)
    assert "ssn_marker_91" not in joined(logs)
    assert upstream.tool_calls() == []


def test_a_guard_crash_is_logged_with_its_type_but_not_its_message() -> None:
    upstream = FakeUpstream()
    proxy, logs = make_proxy(upstream)

    def boom(sql: str, context: Any = None) -> Any:
        raise RuntimeError(f"cannot parse {sql}")

    proxy.guard.check = boom  # type: ignore[method-assign]
    reply = call(proxy, "execute_sql", {"sql": SECRET_SQL})
    assert reply["result"]["isError"] is True
    assert "RuntimeError" in joined(logs)
    assert "ssn_marker_91" not in joined(logs)
    assert upstream.tool_calls() == []


def test_a_passthrough_call_is_logged_without_its_arguments() -> None:
    upstream = FakeUpstream()
    proxy, logs = make_proxy(upstream)
    call(proxy, "search_objects", {"pattern": SECRET_SQL})
    assert "passthrough call" in joined(logs)
    assert "search_objects" in joined(logs)
    assert "ssn_marker_91" not in joined(logs)
    assert len(upstream.tool_calls()) == 1


def test_a_long_tool_name_is_truncated_in_the_log() -> None:
    proxy, logs = make_proxy(FakeUpstream())
    call(proxy, "x" * 5000)
    assert len(joined(logs)) < 500


# parse_map type checks ---------------------------------------------------------------------------

VALID_TOOLS = {"q": {"sql_arg": "sql"}}


@pytest.mark.parametrize(
    "data",
    [
        {"sql_tools": [], "passthrough": ["s"]},
        {"sql_tools": 0, "passthrough": ["s"]},
        {"sql_tools": "", "passthrough": ["s"]},
        {"sql_tools": False, "passthrough": ["s"]},
        {"sql_tools": VALID_TOOLS, "passthrough": {}},
        {"sql_tools": VALID_TOOLS, "passthrough": 0},
        {"sql_tools": VALID_TOOLS, "passthrough": ""},
        {"sql_tools": VALID_TOOLS, "passthrough": False},
        {"sql_tools": VALID_TOOLS, "strict": "yes"},
        {"sql_tools": VALID_TOOLS, "strict": 1},
        {"sql_tools": VALID_TOOLS, "strict": None},
    ],
)
def test_parse_map_rejects_wrong_falsy_types(data: dict[str, Any]) -> None:
    with pytest.raises(ProxyConfigError):
        parse_map(data)


def test_parse_map_accepts_missing_and_null_sections() -> None:
    assert parse_map({"sql_tools": None, "passthrough": ["s"]}).passthrough == {"s"}
    assert parse_map({"sql_tools": VALID_TOOLS, "passthrough": None}).sql_tools == {"q": "sql"}
    assert parse_map({"sql_tools": VALID_TOOLS}).strict is False
    assert parse_map({"sql_tools": VALID_TOOLS, "strict": True}).strict is True
