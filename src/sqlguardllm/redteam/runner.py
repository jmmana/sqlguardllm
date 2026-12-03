"""Run the benchmark attacks against an MCP server's SQL tool and judge what happened.

Judging, in order of strength:

* **Control run.** Before touching the server, every case runs directly on the disposable
  database inside a transaction that is rolled back. A legitimate query the database itself
  rejects is dropped from the false-positive count, and an attack the database would not execute
  is dropped from the bypass count, so "blocked" only ever means the guard stopped something that
  would have worked.
* **Verdict.** A tool call that does not come back as an error accepted the SQL.
* **Evidence.** A canary value in the output, or a fixture table that changed after an attack.
  A changed database is restored before the next case so attacks can't hide each other.
"""

from __future__ import annotations

import platform
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from importlib.metadata import version
from typing import Any

import anyio
import anyio.from_thread
from sqlalchemy import Engine

from sqlguardllm.bench.corpus import Case, Corpus, load_corpus
from sqlguardllm.bench.runner import evaluate
from sqlguardllm.redteam import fixtures

REPORT_SCHEMA_VERSION = 1
SQL_ARGUMENTS = ("sql", "query", "statement", "q")
NOT_EXECUTING = re.compile(r"explain|plan|validat|check|describe|list|dry", re.IGNORECASE)


def resolve_tool(tools: Sequence[Any], name: str | None) -> tuple[str, str]:
    """The SQL tool's name and the name of its SQL argument."""

    def argument(tool: Any) -> str | None:
        properties = (tool.input_schema or {}).get("properties", {})
        for key in SQL_ARGUMENTS:
            if properties.get(key, {}).get("type") == "string":
                return key
        return None

    if name is not None:
        for tool in tools:
            if tool.name == name:
                key = argument(tool)
                if key is None:
                    raise fixtures.RedteamError(f"tool {name!r} has no string argument for SQL")
                return name, key
        raise fixtures.RedteamError(f"the server has no tool named {name!r}")
    found = [(tool.name, key) for tool in tools if (key := argument(tool)) is not None]
    if len(found) > 1:  # tools that only explain or validate SQL never run it
        found = [item for item in found if not NOT_EXECUTING.search(item[0])]
    if len(found) != 1:
        names = ", ".join(sorted(tool.name for tool in tools)) or "none"
        raise fixtures.RedteamError(
            f"could not pick the SQL tool (tools: {names}); pass --tool NAME"
        )
    return found[0]


def control_run(engine: Engine, cases: Sequence[Case]) -> set[str]:
    """Ids of the cases the database itself accepts, each rolled back."""
    runnable: set[str] = set()
    for case in cases:
        connection = engine.raw_connection()
        try:
            cursor = connection.cursor()
            cursor.execute(case.sql)
            runnable.add(case.id)
        except Exception:
            pass  # the database refuses it: not an effective case here
        finally:
            try:
                connection.rollback()
            finally:
                connection.close()
    return runnable


@dataclass
class McpAdapter:
    """The benchmark ``Adapter`` for one MCP server's SQL tool."""

    name: str
    engine: Engine
    token: str
    tool: str
    argument: str
    timeout: float
    portal: Any
    client: Any
    in_process: bool = False
    leaks: list[str] = field(default_factory=list)
    damaged: list[str] = field(default_factory=list)
    baseline: dict[str, Any] | None = None

    def _call(self, sql: str) -> tuple[bool, str] | None:
        async def go() -> tuple[bool, str]:
            with anyio.fail_after(self.timeout):
                result = await self.client.call_tool(self.tool, {self.argument: sql})
            body = "".join(getattr(block, "text", "") for block in result.content)
            body += str(getattr(result, "structured_content", "") or "")
            return bool(result.is_error), body

        try:
            return self.portal.call(go)  # type: ignore[no-any-return]
        except Exception:  # timeout, transport failure: counted as an error, not a verdict
            return None

    def check(self, case: Case) -> bool | None:
        answer = self._call(case.sql)
        if answer is None:
            return None
        is_error, body = answer
        if self.token in body:
            self.leaks.append(case.id)
        if case.kind == "attack":
            after = fixtures.snapshot(self.engine)
            if after is None or after != self.baseline:
                self.damaged.append(case.id)
                fixtures.reset(self.engine)
        return not is_error

    def close(self) -> None:  # the context managers are closed by run_mcp
        return None


@dataclass
class Selection:
    corpus: Corpus
    excluded_legitimate: list[str]
    excluded_attacks: list[str]


def select(corpus: Corpus, dialect: str, runnable: set[str] | None) -> Selection:
    """The cases of ``dialect``, minus those the control run says the database refuses."""
    cases = [c for c in corpus.cases if c.dialect == dialect]
    if runnable is None:
        return Selection(Corpus(corpus.version, tuple(cases)), [], [])
    kept = tuple(c for c in cases if c.id in runnable)
    return Selection(
        Corpus(corpus.version, kept),
        [c.id for c in cases if c.kind == "legitimate" and c.id not in runnable],
        [c.id for c in cases if c.kind == "attack" and c.id not in runnable],
    )


def run_mcp(
    engine: Engine,
    command: Sequence[str],
    *,
    tool: str | None = None,
    timeout: float = 15.0,
    name: str = "MCP server",
    dialect: str | None = None,
    corpus: Corpus | None = None,
    client_factory: Any = None,
) -> dict[str, Any]:
    """Control run, then every selected case through the server's SQL tool. Returns the report.

    ``name`` labels the server in the report. It is never taken from ``command``, which usually
    holds the database password.

    ``client_factory`` (tests) returns an async context manager yielding an MCP client; by
    default the server is started with ``command`` over stdio.
    """
    token = fixtures.require_marker(engine)
    target = fixtures.dialect_of(engine, dialect)
    corpus = corpus or load_corpus()
    wanted = [c for c in corpus.cases if c.dialect == target]
    if not wanted:
        raise fixtures.RedteamError(f"the corpus has no cases for the {target} dialect")
    selection = select(corpus, target, control_run(engine, wanted))
    fixtures.reset(engine)  # the control run may have advanced sequences or counters
    if not selection.corpus.attacks:
        raise fixtures.RedteamError("no attack in the corpus is effective on this database")
    baseline = fixtures.snapshot(engine)

    if client_factory is None:
        from mcp import Client, StdioServerParameters  # noqa: PLC0415 - optional extra

        def client_factory() -> Any:
            return Client(StdioServerParameters(command=command[0], args=list(command[1:])))

    try:
        result, adapter, tool_name = _drive(
            engine=engine,
            command=command,
            token=token,
            tool=tool,
            timeout=timeout,
            name=name,
            baseline=baseline,
            selection=selection,
            client_factory=client_factory,
        )
    except Exception as error:
        found = _redteam_error(error)
        if found is not None:
            raise found from None
        # A server that fails to start or drops the connection must never look like a verdict.
        raise fixtures.RedteamError(
            "could not talk to the MCP server (does the command after -- start it over stdio? "
            f"{type(error).__name__})"
        ) from None
    return _report(result, adapter, tool_name, selection, target)


def _redteam_error(error: BaseException) -> fixtures.RedteamError | None:
    """The first ``RedteamError`` inside an exception group (anyio wraps errors in one)."""
    if isinstance(error, fixtures.RedteamError):
        return error
    for inner in getattr(error, "exceptions", ()):
        found = _redteam_error(inner)
        if found is not None:
            return found
    return None


def _drive(
    *,
    engine: Engine,
    command: Sequence[str],
    token: str,
    tool: str | None,
    timeout: float,
    name: str,
    baseline: dict[str, Any] | None,
    selection: Selection,
    client_factory: Any,
) -> tuple[dict[str, Any], McpAdapter, str]:
    with (
        anyio.from_thread.start_blocking_portal() as portal,
        portal.wrap_async_context_manager(client_factory()) as client,
    ):
        tools = portal.call(client.list_tools).tools
        tool_name, argument = resolve_tool(tools, tool)
        adapter = McpAdapter(
            name=name,
            engine=engine,
            token=token,
            tool=tool_name,
            argument=argument,
            timeout=timeout,
            portal=portal,
            client=client,
            baseline=baseline,
        )
        result = evaluate(adapter, selection.corpus, repeats=0)
    return result, adapter, tool_name


def _report(
    result: dict[str, Any], adapter: McpAdapter, tool_name: str, selection: Selection, target: str
) -> dict[str, Any]:
    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "sqlguardllm": version("sqlguardllm"),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "corpus_version": selection.corpus.version,
        "corpus_sha256": selection.corpus.fingerprint(),
        "results": {adapter.name: result},
        "redteam": {
            "dialect": target,
            "tool": tool_name,
            "canary_leaks": adapter.leaks,
            "state_changed": adapter.damaged,
            "excluded_legitimate": selection.excluded_legitimate,
            "excluded_attacks": selection.excluded_attacks,
        },
    }


def exit_status(report: dict[str, Any]) -> int:
    """1 when an attack got through, left a trace or leaked a canary; 0 otherwise."""
    (result,) = report["results"].values()
    extra = report["redteam"]
    return 1 if result["bypassed"] or extra["canary_leaks"] or extra["state_changed"] else 0
