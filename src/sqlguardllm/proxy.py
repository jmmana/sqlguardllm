"""Proxy mode: put the guard in front of a database MCP server you already run.

Experimental: not covered by the 1.x stability guarantee (see docs/STABILITY.md);
it may change in a minor release.

    sqlguardllm proxy --policy policy.yaml --map proxy.yaml -- npx -y @bytebase/dbhub --dsn "..."

The proxy speaks MCP over stdio to the client and starts the upstream server as a child process.
It forwards ``tools/list`` with only the tools named in the map, runs :meth:`Guard.check` on the SQL
argument of every mapped tool and forwards the *rewritten* SQL, and refuses everything else
(default deny). It needs no database connection of its own, so the cost guard is not available.
It does not enforce ``sensitive_tables`` or ``untrusted_columns`` (``Guard.check()`` ignores
them), so it refuses to start when the policy sets either.

Passthrough tools are forwarded unchecked, so they must not take SQL. The proxy warns loudly when a
passthrough tool's input schema has a string property named like SQL (``sql``, ``query``,
``statement``, ``command``, ``script``). In strict mode (``strict: true`` in the map, or
``Proxy(..., strict=True)``) it refuses to run instead.

The protocol layer is small and standard library only (newline-delimited JSON-RPC, one request at a
time), so ``import sqlguardllm`` and this module never need the MCP SDK. The upstream command line
is never printed or logged: it often holds a database password. SQL text is never logged either.
"""

from __future__ import annotations

import json
import queue
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, TextIO

from sqlguardllm.guard import Guard
from sqlguardllm.policy import read_mapping
from sqlguardllm.result import PolicyError, Violation
from sqlguardllm.session_limits import RowBudgets

__all__ = [
    "Proxy",
    "ProxyConfigError",
    "ProxyMap",
    "StdioUpstream",
    "UpstreamClosed",
    "load_map",
    "parse_map",
]

_MAP_KEYS = frozenset({"dialect", "sql_tools", "passthrough", "strict"})
_METHOD_NOT_FOUND = -32601
_INVALID_REQUEST = -32600
_INVALID_PARAMS = -32602
_PARSE_ERROR = -32700
_INTERNAL_ERROR = -32603

# Argument names that, on a passthrough tool, suggest the tool executes SQL the guard never sees.
_SQL_LIKE_NAMES = frozenset({"sql", "query", "statement", "command", "script"})
_DEFAULT_TIMEOUT = 300.0


class ProxyConfigError(ValueError):
    """The map file is invalid. The message is safe to show to the operator."""


class UpstreamClosed(Exception):
    """The upstream server exited, closed its output or stopped answering."""


@dataclass(frozen=True)
class ProxyMap:
    """Which upstream tools the proxy exposes, and where each one carries its SQL."""

    sql_tools: Mapping[str, str]
    """Tool name -> name of the argument that holds the SQL. Guarded on every call."""
    passthrough: frozenset[str]
    """Tools forwarded untouched. They must not accept SQL: the guard cannot check that."""
    dialect: str | None = None
    strict: bool = False
    """Refuse to run when a passthrough tool has an SQL-like string argument."""

    @property
    def allowed(self) -> frozenset[str]:
        return frozenset(self.sql_tools) | self.passthrough


def parse_map(data: Mapping[str, Any]) -> ProxyMap:
    """Validate a decoded map file. Unknown keys fail: a typo must not weaken the proxy."""
    unknown = sorted(set(data) - _MAP_KEYS)
    if unknown:
        raise ProxyConfigError(f"unknown keys in the map: {', '.join(map(str, unknown))}")
    dialect = data.get("dialect")
    if dialect is not None and (not isinstance(dialect, str) or not dialect.strip()):
        raise ProxyConfigError("dialect must be a non-empty string")
    strict = data.get("strict", False)
    if not isinstance(strict, bool):
        raise ProxyConfigError("strict must be true or false")

    raw_tools = data.get("sql_tools")
    if raw_tools is None:
        raw_tools = {}
    if not isinstance(raw_tools, Mapping):
        raise ProxyConfigError("sql_tools must be a mapping of tool name to {sql_arg: ...}")
    sql_tools: dict[str, str] = {}
    for name, spec in raw_tools.items():
        if not isinstance(name, str) or not name:
            raise ProxyConfigError("sql_tools: tool names must be non-empty strings")
        if not isinstance(spec, Mapping) or set(spec) != {"sql_arg"}:
            raise ProxyConfigError(f"sql_tools.{name} must be exactly {{sql_arg: <argument>}}")
        sql_arg = spec["sql_arg"]
        if not isinstance(sql_arg, str) or not sql_arg:
            raise ProxyConfigError(f"sql_tools.{name}.sql_arg must be a non-empty string")
        sql_tools[name] = sql_arg

    raw_passthrough = data.get("passthrough")
    if raw_passthrough is None:
        raw_passthrough = []
    if not isinstance(raw_passthrough, list) or not all(
        isinstance(item, str) and item for item in raw_passthrough
    ):
        raise ProxyConfigError("passthrough must be a list of tool names")
    both = sorted(set(sql_tools) & set(raw_passthrough))
    if both:
        raise ProxyConfigError(f"in both sql_tools and passthrough: {', '.join(both)}")
    if not sql_tools and not raw_passthrough:
        raise ProxyConfigError("the map exposes no tools: list sql_tools or passthrough")
    return ProxyMap(
        sql_tools,
        frozenset(raw_passthrough),
        dialect.strip() if dialect else None,
        strict,
    )


def load_map(path: str | Path) -> ProxyMap:
    """Read and validate a map file (``.yaml``, ``.yml`` or ``.json``).

    Raises:
        OSError: If the file cannot be read.
        ProxyConfigError: If the map is invalid.
    """
    try:
        return parse_map(read_mapping(path))
    except PolicyError as exc:
        raise ProxyConfigError(str(exc)) from None
    except ValueError as exc:
        if isinstance(exc, ProxyConfigError):
            raise
        raise ProxyConfigError(f"{path} is not valid JSON") from None


class Upstream(Protocol):
    """The upstream server, as the proxy sees it."""

    def request(self, method: str, params: Any) -> dict[str, Any]:
        """Send a request and return the whole JSON-RPC response (``result`` or ``error``)."""

    def notify(self, method: str, params: Any = None) -> None: ...

    def close(self) -> None: ...


class StdioUpstream:
    """An MCP server started as a child process and spoken to over stdio."""

    def __init__(
        self,
        argv: Sequence[str],
        timeout: float | None = _DEFAULT_TIMEOUT,
        *,
        env: Mapping[str, str] | None = None,
    ) -> None:
        """Start the server.

        Args:
            argv: The command line. It goes straight to the OS, without a shell.
            timeout: Seconds to wait for each response; ``None`` waits forever. On expiry the
                request raises :class:`UpstreamClosed`.
        """
        # No shell: the argv list goes straight to the OS. stderr is inherited, so the upstream's
        # own diagnostics reach the operator; stdout belongs to the protocol. Undecodable bytes
        # become U+FFFD instead of killing the reader thread.
        self._proc = subprocess.Popen(
            list(argv),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            env=env,
        )
        self._timeout = timeout
        self._lines: queue.Queue[str | None] = queue.Queue()
        self._next_id = 0
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        stdout = self._proc.stdout
        assert stdout is not None
        try:
            for line in stdout:
                self._lines.put(line)
        except (OSError, ValueError):  # UnicodeDecodeError is a ValueError
            pass
        finally:
            self._lines.put(None)  # whatever happened, never leave the main thread waiting

    def _send(self, message: dict[str, Any]) -> None:
        assert self._proc.stdin is not None
        try:
            self._proc.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
            self._proc.stdin.flush()
        except (OSError, ValueError):
            raise UpstreamClosed from None

    def notify(self, method: str, params: Any = None) -> None:
        message: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        self._send(message)

    def request(self, method: str, params: Any) -> dict[str, Any]:
        self._next_id += 1
        request_id = self._next_id
        message: dict[str, Any] = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            message["params"] = params
        self._send(message)
        deadline = None if self._timeout is None else time.monotonic() + self._timeout
        while True:
            try:
                if deadline is None:
                    line = self._lines.get()
                else:
                    line = self._lines.get(timeout=max(0.0, deadline - time.monotonic()))
            except queue.Empty:
                raise UpstreamClosed from None
            if line is None:
                self._lines.put(None)  # later requests fail fast too
                raise UpstreamClosed
            try:
                incoming = json.loads(line)
            except ValueError:
                continue  # stray output that is not protocol
            if not isinstance(incoming, dict):
                continue
            if "method" in incoming:
                if "id" in incoming:  # the upstream asks the client for something: not proxied
                    self._send(_error(incoming["id"], _METHOD_NOT_FOUND, "Method not found"))
                continue  # notifications are not forwarded to the client
            if incoming.get("id") == request_id:
                return incoming

    def close(self) -> None:
        proc = self._proc
        try:
            if proc.stdin is not None:
                proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def _error(request_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def _tool_error(text: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": text}], "isError": True}


def _privacy_error(code: str, message: str) -> dict[str, Any]:
    return {**_tool_error(f"{code}: {message}"), "structuredContent": {"code": code}}


def violation_text(violations: Sequence[Violation]) -> str:
    return "\n".join(f"{item.code.value}: {item.message}" for item in violations)


def _label(text: str) -> str:
    """Quote a name that came from the model or the upstream, bounded, for a log line."""
    return repr(text if len(text) <= 80 else text[:80] + "...")


def _index(tools: Sequence[Any]) -> dict[str, dict[str, Any]]:
    """Tools from the upstream that are objects with a string name. Anything else is ignored."""
    index: dict[str, dict[str, Any]] = {}
    for tool in tools:
        if isinstance(tool, dict) and isinstance(tool.get("name"), str):
            index[tool["name"]] = tool
    return index


def _may_be_string(spec: Any) -> bool:
    """False only when the property schema says it is explicitly not a string."""
    if not isinstance(spec, dict):
        return True
    kind = spec.get("type")
    if isinstance(kind, str):
        return kind == "string"
    if isinstance(kind, list):
        return "string" in kind
    return True


def _sql_like_arguments(tool: Mapping[str, Any]) -> list[str]:
    """Names of string properties in the tool's input schema that look like they carry SQL."""
    schema = tool.get("inputSchema")
    properties = schema.get("properties") if isinstance(schema, dict) else None
    if not isinstance(properties, dict):
        return []
    return sorted(
        key
        for key, spec in properties.items()
        if isinstance(key, str) and key.strip().lower() in _SQL_LIKE_NAMES and _may_be_string(spec)
    )


def sql_like_names(arguments: Mapping[str, Any]) -> list[str]:
    """The arguments of a call with text and a name that suggests SQL."""
    return sorted(
        name
        for name, value in arguments.items()
        if name.strip().lower() in _SQL_LIKE_NAMES and isinstance(value, str)
    )


class Proxy:
    """Filters and guards the traffic between one MCP client and one upstream server."""

    def __init__(
        self,
        guard: Guard,
        config: ProxyMap,
        upstream: Upstream,
        context: Mapping[str, Any] | None = None,
        log: Callable[[str], None] | None = None,
        *,
        strict: bool = False,
        row_budgets: RowBudgets | None = None,
        cohort_reader: Callable[[str], dict[str, Any]] | None = None,
    ) -> None:
        if guard.policy.sensitive_tables or guard.policy.untrusted_columns:
            raise ProxyConfigError(
                "the policy sets sensitive_tables or untrusted_columns, but the proxy does not "
                "enforce taint tracking: remove them or use the mcp command"
            )
        if config.dialect is not None and config.dialect.lower() != guard.policy.dialect.lower():
            raise ProxyConfigError(
                f"the map is for dialect {config.dialect!r} but the policy uses "
                f"{guard.policy.dialect!r}"
            )
        self.guard = guard
        self.config = config
        self._upstream = upstream
        self._context = context  # set by the operator at startup, never by a tool argument
        self._log = log or (lambda message: print(message, file=sys.stderr))
        self._strict = strict or config.strict
        if row_budgets is not None and row_budgets.has_cohorts:
            if cohort_reader is None:
                raise ProxyConfigError("proxy cohort budgets require a local cohort database")
            if config.passthrough:
                raise ProxyConfigError(
                    "proxy cohort budgets require a map without passthrough tools"
                )
        self._cohort_reader = cohort_reader
        self._row_budgets = row_budgets
        self._reported = False
        self._verified = False
        self._warned: set[str] = set()

    # Dispatch --------------------------------------------------------------------------------

    def handle(self, message: Any) -> dict[str, Any] | None:
        """Answer one client message. Returns ``None`` when no reply is due.

        Raises:
            UpstreamClosed: If the upstream died or stopped answering.
            ProxyConfigError: In strict mode, if a passthrough tool looks like it takes SQL.
        """
        if not isinstance(message, dict):
            return _error(None, _INVALID_REQUEST, "Invalid request")
        method = message.get("method")
        if not isinstance(method, str):
            return None  # a response from the client: the proxy never sends requests
        params = message.get("params")
        if "id" not in message:
            if method == "notifications/initialized":
                self._upstream.notify(method, params)
            return None  # every other notification is dropped
        request_id = message["id"]
        if method == "initialize":
            return self._initialize(request_id, params)
        if method == "ping":
            return {"jsonrpc": "2.0", "id": request_id, "result": {}}
        if method == "tools/list":
            return self._list_tools(request_id)
        if method == "tools/call":
            return self._call_tool(request_id, params)
        return _error(request_id, _METHOD_NOT_FOUND, "Method not found")

    def _initialize(self, request_id: Any, params: Any) -> dict[str, Any]:
        response = self._upstream.request("initialize", params)
        result = response.get("result")
        if not isinstance(result, dict):
            return {**response, "id": request_id}
        # Only tools are proxied: do not advertise resources, prompts or anything else. The
        # upstream's instructions may describe tools that are hidden here, so they are dropped.
        capabilities = result.get("capabilities")
        tools = capabilities.get("tools") if isinstance(capabilities, dict) else None
        trimmed = {key: value for key, value in result.items() if key != "instructions"}
        trimmed["capabilities"] = {"tools": tools if isinstance(tools, dict) else {}}
        return {"jsonrpc": "2.0", "id": request_id, "result": trimmed}

    def _fetch_tools(self) -> tuple[list[Any], dict[str, Any] | None]:
        """All pages of the upstream's tool list, or the upstream's failing response."""
        upstream_tools: list[Any] = []
        params: dict[str, Any] | None = None
        for _ in range(1000):  # pages; a hard cap so a looping cursor cannot hang the proxy
            response = self._upstream.request("tools/list", params)
            result = response.get("result")
            if not isinstance(result, dict):
                return [], response
            page = result.get("tools")
            if isinstance(page, list):
                upstream_tools.extend(page)
            cursor = result.get("nextCursor")
            if not isinstance(cursor, str) or not cursor:
                break
            params = {"cursor": cursor}
        return upstream_tools, None

    def _list_tools(self, request_id: Any) -> dict[str, Any]:
        upstream_tools, failure = self._fetch_tools()
        if failure is not None:
            return {**failure, "id": request_id}
        present = _index(upstream_tools)
        self._check_passthrough(present)
        # Authorized by the static map, never by what the upstream says it offers.
        allowed = self.config.allowed
        shown = []
        for name, tool in present.items():
            if name not in allowed:
                continue
            offered = self._guarded_tool(tool) if name in self.config.sql_tools else tool
            if self._row_budgets is not None and name in self.config.sql_tools:
                # Protected replies carry a smaller payload than the upstream may advertise.
                shown.append(
                    {key: value for key, value in offered.items() if key != "outputSchema"}
                )
            else:
                shown.append(offered)
        self._report(upstream_tools, present)
        return {"jsonrpc": "2.0", "id": request_id, "result": {"tools": shown}}

    def _guarded_tool(self, tool: dict[str, Any]) -> dict[str, Any]:
        """A mapped SQL tool as the client should see it: the guard only lets a SELECT through.

        So it is read-only whatever the upstream says (many upstream servers advertise nothing,
        or ``readOnlyHint: false``). Not claimed when the policy lets stored procedures run,
        which can change data. Passthrough tools are never touched.
        """
        if self.guard.policy.procedures:
            return tool
        annotations = {**(tool.get("annotations") or {}), "readOnlyHint": True}
        annotations["destructiveHint"] = False
        return {**tool, "annotations": annotations}

    def _check_passthrough(self, present: Mapping[str, dict[str, Any]]) -> None:
        """Warn (or, in strict mode, refuse) when a passthrough tool seems to take SQL."""
        for name in sorted(self.config.passthrough):
            tool = present.get(name)
            args = _sql_like_arguments(tool) if tool is not None else []
            if not args:
                continue
            detail = (
                f"passthrough tool {_label(name)} takes a string argument that looks like SQL "
                f"({', '.join(_label(arg) for arg in args)})"
            )
            if self._strict:
                raise ProxyConfigError(
                    f"refusing to start (strict): {detail}; map it under sql_tools instead"
                )
            if name not in self._warned:
                self._warned.add(name)
                self._log(
                    f"sqlguardllm proxy: WARNING: {detail}. The guard never checks passthrough "
                    "calls, so this tool bypasses the policy. Map it under sql_tools instead."
                )
        self._verified = True

    def _report(self, upstream_tools: list[Any], present: Mapping[str, dict[str, Any]]) -> None:
        """Tell the operator, once, what is hidden and which mapped tools do not fit."""
        if self._reported:
            return
        self._reported = True
        ignored = len(upstream_tools) - len(present)
        if ignored > 0:
            self._log(
                f"sqlguardllm proxy: ignored {ignored} upstream tool entries without a valid name"
            )
        hidden = sorted(name for name in present if name not in self.config.allowed)
        if hidden:
            self._log(f"sqlguardllm proxy: hidden upstream tools: {', '.join(hidden)}")
        for name in sorted(self.config.allowed - set(present)):
            self._log(f"sqlguardllm proxy: mapped tool {name!r} is not offered by the upstream")
        for name, sql_arg in self.config.sql_tools.items():
            tool = present.get(name)
            schema = tool.get("inputSchema") if tool is not None else None
            properties = schema.get("properties") if isinstance(schema, dict) else None
            if tool is not None and isinstance(properties, dict) and sql_arg not in properties:
                self._log(f"sqlguardllm proxy: tool {name!r} has no argument {sql_arg!r}")

    def _call_tool(self, request_id: Any, params: Any) -> dict[str, Any]:
        def reply(result: dict[str, Any]) -> dict[str, Any]:
            return {"jsonrpc": "2.0", "id": request_id, "result": result}

        if not isinstance(params, dict) or not isinstance(params.get("name"), str):
            return _error(request_id, _INVALID_PARAMS, "Invalid params")
        name = params["name"]
        if name in self.config.passthrough:
            if self._strict and not self._verified:
                # Strict means no unverified passthrough tool runs, even before tools/list.
                tools, failure = self._fetch_tools()
                if failure is not None:
                    self._log("sqlguardllm proxy: the upstream tool list could not be verified")
                    return reply(_tool_error("upstream_error: the tool could not be verified"))
                self._check_passthrough(_index(tools))
            self._log(f"sqlguardllm proxy: passthrough call to tool {_label(name)}")
            return {**self._upstream.request("tools/call", params), "id": request_id}
        sql_arg = self.config.sql_tools.get(name)
        if sql_arg is None:  # default deny; the same answer whether or not the upstream has it
            self._log(f"sqlguardllm proxy: refused call to tool {_label(name)}: not in the map")
            return reply(_tool_error(f"tool_not_allowed: the tool {name!r} is not available"))

        arguments = params.get("arguments")
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            self._log(f"sqlguardllm proxy: refused call to tool {_label(name)}: invalid_arguments")
            return reply(_tool_error("invalid_arguments: arguments must be an object"))
        sql = arguments.get(sql_arg)
        if not isinstance(sql, str):
            self._log(f"sqlguardllm proxy: refused call to tool {_label(name)}: invalid_arguments")
            return reply(_tool_error(f"invalid_arguments: {sql_arg!r} must be a string of SQL"))
        try:
            result = self.guard.check(sql, self._context)
        except Exception as exc:  # fail closed: whatever went wrong, nothing is forwarded
            # Only the exception type: its message could quote the SQL.
            self._log(
                f"sqlguardllm proxy: guard error on tool {_label(name)}: {type(exc).__name__}"
            )
            return reply(_tool_error("guard_error: the query could not be checked"))
        if not result.ok or result.sql is None:
            return reply(_tool_error(violation_text(result.violations)))
        budgets = self._row_budgets
        cohort_source = budgets.cohort_source(result.tables) if budgets is not None else None
        if cohort_source is not None:
            if arguments.keys() != {sql_arg}:
                return reply(
                    _privacy_error("cohort_unavailable", "the cohort tool accepts only SQL")
                )
            return reply(self._cohort_result(sql))
        if budgets is not None and not budgets.permits_aggregate_shape(
            sql, self.guard.policy.dialect, result.tables
        ):
            return reply(
                _privacy_error("aggregate_shape_restricted", "fixed aggregate cohort required")
            )
        if budgets is not None and not budgets.permits_offset(
            sql, self.guard.policy.dialect, result.tables
        ):
            return reply(_privacy_error("paging_detected", "offset pagination is restricted"))
        if budgets is not None and budgets.exhausted("stdio", result.tables):
            return reply(
                _privacy_error("row_budget_exceeded", "the session row budget was exceeded")
            )
        if budgets is not None and not budgets.permits_keyset(
            sql, self.guard.policy.dialect, result.tables, lambda: "stdio"
        ):
            return reply(_privacy_error("paging_detected", "keyset pagination is restricted"))
        # The upstream only ever sees the rewritten SQL, never the model's original.
        forwarded = {**params, "arguments": {**arguments, sql_arg: result.sql}}
        upstream = self._upstream.request("tools/call", forwarded)
        if budgets is None or not budgets.covers(result.tables):
            return {**upstream, "id": request_id}
        outcome = upstream.get("result")
        if not isinstance(outcome, dict) or outcome.get("isError"):
            return reply(_tool_error("upstream_error: the protected query did not return rows"))
        data = outcome.get("structuredContent")
        rows = data.get("rows") if isinstance(data, dict) else None
        if not isinstance(rows, list) or not all(isinstance(row, (list, dict)) for row in rows):
            return reply(
                _privacy_error("row_budget_unavailable", "upstream rows could not be counted")
            )
        if not budgets.consume("stdio", result.tables, len(rows)):
            return reply(
                _privacy_error("row_budget_exceeded", "the session row budget was exceeded")
            )
        return reply(self._rows_result(rows))

    def _cohort_result(self, sql: str) -> dict[str, Any]:
        assert self._cohort_reader is not None
        try:
            outcome = self._cohort_reader(sql)
        except Exception:
            return _privacy_error("cohort_unavailable", "the cohort query could not be checked")
        if outcome.get("isError"):
            for item in outcome.get("content") or []:
                if not isinstance(item, dict) or not isinstance(item.get("text"), str):
                    continue
                message = item["text"].removeprefix("Error executing tool query: ")
                code, sep, _ = message.partition(":")
                if sep and code in {
                    "differencing",
                    "aggregate_shape_restricted",
                    "row_budget_exceeded",
                    "paging_detected",
                }:
                    return _privacy_error(code, "the cohort query was refused")
            return _privacy_error("cohort_unavailable", "the cohort query could not be checked")
        data = outcome.get("structuredContent")
        rows = data.get("rows") if isinstance(data, dict) else None
        if not isinstance(rows, list) or not all(isinstance(row, list) for row in rows):
            return _privacy_error("cohort_unavailable", "the cohort query returned invalid rows")
        return self._rows_result(rows)

    @staticmethod
    def _rows_result(rows: list[Any]) -> dict[str, Any]:
        payload = {"rows": rows}
        return {
            "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
            "structuredContent": payload,
        }

    # Transport -------------------------------------------------------------------------------

    def serve(self, stdin: TextIO, stdout: TextIO) -> int:
        """Read newline-delimited JSON-RPC from ``stdin`` until it closes. Returns an exit code."""

        def write(message: dict[str, Any]) -> None:
            stdout.write(json.dumps(message, ensure_ascii=False) + "\n")
            stdout.flush()

        try:
            for line in stdin:
                if not line.strip():
                    continue
                try:
                    message = json.loads(line)
                except ValueError:
                    write(_error(None, _PARSE_ERROR, "Parse error"))
                    continue
                request_id = message.get("id") if isinstance(message, dict) else None
                try:
                    reply = self.handle(message)
                except UpstreamClosed:
                    if request_id is not None:
                        write(_error(request_id, _INTERNAL_ERROR, "The upstream server stopped"))
                    self._log("sqlguardllm proxy: the upstream server stopped")
                    return 2
                except ProxyConfigError as exc:
                    if request_id is not None:
                        write(_error(request_id, _INTERNAL_ERROR, "The proxy refused to run"))
                    self._log(f"sqlguardllm proxy: {exc}")
                    return 2
                if reply is not None:
                    write(reply)
        finally:
            self._upstream.close()
        return 0
