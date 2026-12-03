"""Query plans read from ``EXPLAIN`` output: cost, rows and which tables are scanned in full.

Pure functions, no database access. The caller runs the statements and hands over the text.
Never ``ANALYZE``: that would run the query.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any
from xml.etree import ElementTree

__all__ = [
    "ENGINES",
    "CostEstimate",
    "Scan",
    "explain_statement",
    "explain_statements",
    "parse_plan",
    "parse_plan_cost",
]

#: Backends a plan can be read for, with what each plan can tell.
ENGINES: dict[str, frozenset[str]] = {
    "postgresql": frozenset({"cost", "rows", "scans"}),
    "mysql": frozenset({"cost", "rows", "scans"}),
    "mssql": frozenset({"cost", "rows", "scans"}),
    "duckdb": frozenset({"rows", "scans"}),
    "sqlite": frozenset({"scans"}),
}


@dataclass(frozen=True)
class Scan:
    """A table access in a plan.

    ``name`` is how the engine labels it: a table, or the alias the query gave it (SQLite and
    MySQL report aliases). ``full`` is true when it reads every row, or every row of an index.
    """

    name: str
    full: bool


@dataclass(frozen=True)
class CostEstimate:
    """What the planner expects, in the engine's own units (not comparable across engines).

    ``cost`` and ``rows`` are ``None`` when the engine's plan does not carry them (SQLite has
    neither, DuckDB has no cost). ``scans`` is left out of comparisons.
    """

    cost: float | None
    rows: float | None = None
    scans: tuple[Scan, ...] = field(default=(), compare=False)


def explain_statements(engine: str, sql: str) -> list[str] | None:
    """The statements that make ``engine`` describe ``sql`` without running it, in order.

    Run them on one connection; the plan is the result of the one that returns it (the last
    but one for SQL Server, whose ``SHOWPLAN`` is a session setting and needs its own batch).
    ``None`` when the backend is not supported.
    """
    if engine in ("postgresql", "duckdb"):
        return [f"EXPLAIN (FORMAT JSON) {sql}"]
    if engine == "mysql":
        return [f"EXPLAIN FORMAT=JSON {sql}"]
    if engine == "sqlite":
        return [f"EXPLAIN QUERY PLAN {sql}"]
    if engine == "mssql":
        return ["SET SHOWPLAN_XML ON", sql, "SET SHOWPLAN_XML OFF"]
    return None


def explain_statement(engine: str, sql: str) -> str | None:
    """The single ``EXPLAIN`` statement for PostgreSQL and MySQL, else ``None`` (kept for callers
    of the first version; use :func:`explain_statements`)."""
    statements = explain_statements(engine, sql)
    return (
        statements[0]
        if statements
        and len(statements) == 1
        and engine
        in (
            "postgresql",
            "mysql",
        )
        else None
    )


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _walk(node: Any) -> Iterable[dict[str, Any]]:
    """Every dict inside ``node``, depth first."""
    stack = [node]
    while stack:
        current = stack.pop()
        if isinstance(current, dict):
            yield current
            stack.extend(current.values())
        elif isinstance(current, list):
            stack.extend(current)


def _mysql_rows(node: Any) -> float | None:
    """The largest row estimate of any table in a MySQL plan (a pessimistic bound)."""
    best: float | None = None
    for current in _walk(node):
        for key in ("rows_examined_per_scan", "rows_produced_per_join"):
            found = _number(current.get(key))
            if found is not None and (best is None or found > best):
                best = found
    return best


def _bare(name: str) -> str:
    """``[dbo].[orders]`` or ``"orders"`` or ``memory.main.orders`` as ``orders``."""
    return name.rsplit(".", 1)[-1].strip('[]"` ')


def _postgres(data: Any) -> CostEstimate:
    try:
        plan = data[0]["Plan"]
        cost = _number(plan["Total Cost"])
    except (KeyError, IndexError, TypeError):
        raise ValueError("the plan has no Total Cost") from None
    if cost is None:
        raise ValueError("the plan has no Total Cost")
    scans = tuple(
        Scan(str(node["Relation Name"]), node.get("Node Type") == "Seq Scan")
        for node in _walk(plan)
        if "Relation Name" in node and "Node Type" in node
    )
    return CostEstimate(cost, _number(plan.get("Plan Rows")), scans)


def _mysql(data: Any) -> CostEstimate:
    try:
        block = data["query_block"]
        cost = _number(block["cost_info"]["query_cost"])
    except (KeyError, TypeError):
        # Plans without cost_info (e.g. "no tables used") cost nothing to read.
        if isinstance(data, dict) and isinstance(data.get("query_block"), dict):
            return CostEstimate(0.0, 0.0)
        raise ValueError("the plan has no query_cost") from None
    if cost is None:
        raise ValueError("the plan has no query_cost")
    scans = tuple(
        Scan(str(table["table_name"]), table.get("access_type") in ("ALL", "index"))
        for node in _walk(block)
        if isinstance(table := node.get("table"), dict) and "table_name" in table
    )
    return CostEstimate(cost, _mysql_rows(block), scans)


def _duckdb(data: Any) -> CostEstimate:
    if not isinstance(data, list):
        raise ValueError("the plan is not a list of operators")
    rows: float | None = None
    scans: list[Scan] = []
    for node in _walk(data):
        info = node.get("extra_info")
        if not isinstance(info, dict):
            continue
        found = _number(info.get("Estimated Cardinality"))
        if found is not None and (rows is None or found > rows):
            rows = found
        name = str(node.get("name", "")).strip()
        if name.startswith("SEQ_SCAN") and "Table" in info:
            scans.append(Scan(_bare(str(info["Table"])), True))
        elif name.endswith("INDEX_SCAN") and "Table" in info:
            scans.append(Scan(_bare(str(info["Table"])), False))
    if rows is None:
        raise ValueError("the plan has no Estimated Cardinality")
    return CostEstimate(None, rows, tuple(scans))


_SQLITE_LINE = re.compile(r"^\s*(SCAN|SEARCH)\s+(?:TABLE\s+)?(\S+)", re.IGNORECASE)


def _sqlite(text: str) -> CostEstimate:
    scans: list[Scan] = []
    for line in text.splitlines():
        found = _SQLITE_LINE.match(line)
        if found is None:
            continue
        name = found.group(2)
        if name.upper() in ("CONSTANT", "SUBQUERY") or name.isdigit():
            continue  # "SCAN CONSTANT ROW", "SCAN SUBQUERY 1": not a table
        scans.append(Scan(_bare(name), found.group(1).upper() == "SCAN"))
    if not text.strip():
        raise ValueError("the plan is empty")
    return CostEstimate(None, None, tuple(scans))


_MSSQL_FULL = frozenset(
    {"Table Scan", "Clustered Index Scan", "Index Scan", "Columnstore Index Scan"}
)


def _mssql(text: str) -> CostEstimate:
    if re.search(r"<!(DOCTYPE|ENTITY)", text, re.IGNORECASE):
        raise ValueError("the plan carries a DOCTYPE")  # a plan never does: refuse, don't expand
    try:
        root = ElementTree.fromstring(text)
    except ElementTree.ParseError:
        raise ValueError("the plan is not valid XML") from None
    cost: float | None = None
    rows: float | None = None
    scans: list[Scan] = []
    for element in root.iter():
        tag = element.tag.rsplit("}", 1)[-1]
        if tag == "StmtSimple":
            found = _number(element.get("StatementSubTreeCost"))
            if found is not None and (cost is None or found > cost):
                cost = found
            estimated = _number(element.get("StatementEstRows"))
            if estimated is not None and (rows is None or estimated > rows):
                rows = estimated
        elif tag == "RelOp" and element.get("PhysicalOp", "").endswith(("Scan", "Seek")):
            full = element.get("PhysicalOp") in _MSSQL_FULL
            for child in element.iter():
                if child.tag.rsplit("}", 1)[-1] == "Object" and child.get("Table"):
                    label = child.get("Alias") or child.get("Table") or ""
                    scans.append(Scan(_bare(label), full))
    if cost is None:
        raise ValueError("the plan has no StatementSubTreeCost")
    return CostEstimate(cost, rows, tuple(scans))


def parse_plan(engine: str, text: str) -> CostEstimate:
    """Read the estimated cost, rows and table scans from the plan text of ``engine``.

    ``engine`` is the SQLAlchemy backend name. The text is the JSON of PostgreSQL, MySQL and
    DuckDB, the lines of SQLite's ``EXPLAIN QUERY PLAN`` and the XML of SQL Server.

    Raises:
        ValueError: If the engine is unsupported or the output has no usable plan.
    """
    if engine not in ENGINES:
        raise ValueError(f"plans are not supported for {engine}")
    if engine == "sqlite":
        return _sqlite(text)
    if engine == "mssql":
        return _mssql(text)
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        raise ValueError("the plan is not valid JSON") from None
    if engine == "postgresql":
        return _postgres(data)
    if engine == "mysql":
        return _mysql(data)
    return _duckdb(data)


parse_plan_cost = parse_plan  # the first version's name
