"""Tainted sessions: reading untrusted columns taints the session; sensitive tables then close.

Pure functions over what ``Guard.explain()`` reports. The taint comes from where the data was
read (which columns the query returned), never from scanning the text of the rows. The session
state itself lives in the MCP server, not here.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from typing import Any

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from sqlguardllm._compiled import Compiled
from sqlguardllm.explain import Explanation
from sqlguardllm.rules._whole_row import may_be_whole_row


def view_taint(
    view_sql: str | None,
    dialect: Any,
    sensitive: Collection[str],
    untrusted: Mapping[str, Collection[str]],
) -> tuple[bool, bool]:
    """Whether a view definition is sensitive and/or untrusted: ``(sensitive, untrusted)``.

    ``sensitive`` holds table base names (casefolded); ``untrusted`` maps a table base name
    (casefolded) to its untrusted column names (casefolded). A view reading a sensitive table is
    sensitive. A view reading an untrusted column (also through ``*`` or a whole-row reference
    of that table) is untrusted. A definition that is missing or can't be parsed is both: fail
    closed.
    """
    if not isinstance(view_sql, str) or not view_sql.strip():
        return True, True
    try:
        tree = sqlglot.parse_one(view_sql, read=dialect)
    except (SqlglotError, ValueError):
        return True, True
    if tree is None:
        return True, True
    tables = {node.name.casefold() for node in tree.find_all(exp.Table) if node.name}
    is_sensitive = bool(tables & {name.casefold() for name in sensitive})
    scan = _scan(view_sql, dialect)
    star = any(True for _ in tree.find_all(exp.Star))
    columns = {col.name.casefold() for col in tree.find_all(exp.Column) if col.name}
    is_untrusted = False
    for table in tables:
        watched = untrusted.get(table)
        if not watched:
            continue
        if star or bool(set(watched) & columns) or _whole_row(table, set(), scan, str(dialect)):
            is_untrusted = True
    return is_sensitive, is_untrusted


def _base(table: str) -> str:
    """The table's own name, casefolded, without its schema or catalog."""
    return table.rsplit(".", 1)[-1].casefold()


def _base_columns(schema: Mapping[Any, Iterable[str]], base: str) -> list[str]:
    """Columns ``Policy.schema`` lists for every table named ``base`` (matched by name alone).

    Several schemas may hold a table of that name: a column counts only when all of them list
    it, so a column of one table never hides a whole-row read of another (fail closed).
    """
    listed = [
        {column.casefold() for column in columns}
        for entry, columns in schema.items()
        if getattr(entry, "name", str(entry)).casefold() == base
    ]
    return sorted(set.intersection(*listed)) if listed else []


def _scan(sql: str | None, dialect: Any) -> tuple[dict[str, set[str]], set[str]] | None:
    """Names the query gives its tables, and the bare identifiers it uses as columns.

    Returns ``(names, bare)``: ``names`` maps every alias and table name (casefolded) to the base
    names of the tables it can refer to; ``bare`` holds the unqualified column identifiers.
    ``None`` when there is no SQL or it can't be parsed.
    """
    if not isinstance(sql, str) or not sql.strip():
        return None
    try:
        tree = sqlglot.parse_one(sql, read=dialect)
    except (SqlglotError, ValueError):
        return None
    if tree is None:
        return None
    names: dict[str, set[str]] = {}
    for node in tree.find_all(exp.Table):
        base = node.name.casefold()
        if not base:
            continue
        names.setdefault(base, set()).add(base)
        if node.alias:
            names.setdefault(node.alias.casefold(), set()).add(base)
    bare = {column.name.casefold() for column in tree.find_all(exp.Column) if not column.table}
    return names, {name for name in bare if name}


def _whole_row(
    base: str,
    unresolved: set[str],
    scan: tuple[dict[str, set[str]], set[str]] | None,
    dialect_name: str = "",
    columns: Iterable[str] = (),
) -> bool:
    """Whether a bare identifier stands for a whole row of the table ``base`` (``SELECT t``)."""
    if scan is None:
        # No SQL to look at: an unresolved identifier might be a row reference. Fail closed.
        return bool(unresolved)
    names, bare = scan
    return any(
        base in names.get(ident, ()) and may_be_whole_row(ident, dialect_name, columns, table=base)
        for ident in set(unresolved) | set(bare)
    )


def reads_untrusted(
    explanation: Explanation, compiled: Compiled, sql: str | None = None
) -> frozenset[str]:
    """The ``table.column`` entries of ``untrusted_columns`` the query reads.

    A star over a table counts as reading all its columns, and so does a whole-row reference (a
    bare identifier equal to the alias or name of the table, as in ``SELECT t FROM tickets t`` or
    ``row_to_json(t)``). A watched table with no column information is assumed read in full. An
    unqualified column whose table couldn't be resolved counts for every table the query reads
    that has a column of that name. Tables are matched by name alone and columns without regard
    to case: matching more only taints more. ``sql`` is the query as written; it defaults to
    ``explanation.sql``.
    """
    untrusted: dict[str, set[str]] = {}
    for entry, columns in compiled.untrusted.items():
        folded: set[str] = {c.casefold() for c in columns}
        untrusted.setdefault(entry.name.casefold(), set()).update(folded)
    found: set[str] = set()
    unresolved = {name.casefold() for name in explanation.unresolved_columns}
    scan: tuple[dict[str, set[str]], set[str]] | None = None
    scanned = False
    for table in explanation.tables:
        base = _base(table)
        watched = untrusted.get(base)
        if not watched:
            continue
        if not scanned:
            source = sql if sql is not None else getattr(explanation, "sql", None)
            scan = _scan(source, compiled.dialect_name)
            scanned = True
        recorded = explanation.columns.get(table)
        used = {"*"} if recorded is None else {column.casefold() for column in recorded}
        whole = "*" in used or _whole_row(
            base, unresolved, scan, compiled.dialect_name, _base_columns(compiled.schema, base)
        )
        watched_set = set(watched)
        hit: set[str] = watched_set if whole else (watched_set & used) | (watched_set & unresolved)
        found.update(f"{table}.{column}" for column in hit)
    return frozenset(found)


def touches_sensitive(explanation: Explanation, compiled: Compiled) -> frozenset[str]:
    """The tables of ``sensitive_tables`` the query reads, by the name the query used."""
    names = {entry.name.casefold() for entry in compiled.sensitive}
    return frozenset(table for table in explanation.tables if _base(table) in names)
