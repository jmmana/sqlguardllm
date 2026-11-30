"""Tainted sessions: reading untrusted columns taints the session; sensitive tables then close.

Pure functions over what ``Guard.explain()`` reports. The taint comes from where the data was
read (which columns the query returned), never from scanning the text of the rows. The session
state itself lives in the MCP server, not here.
"""

from __future__ import annotations

from sqlguardllm._compiled import Compiled
from sqlguardllm.explain import Explanation


def _base(table: str) -> str:
    """The table's own name, casefolded, without its schema or catalog."""
    return table.rsplit(".", 1)[-1].casefold()


def reads_untrusted(explanation: Explanation, compiled: Compiled) -> frozenset[str]:
    """The ``table.column`` entries of ``untrusted_columns`` the query reads.

    A star over a table counts as reading all its columns. An unqualified column whose table
    couldn't be resolved counts for every table the query reads that has a column of that name.
    Tables are matched by name alone and columns without regard to case: matching more only
    taints more.
    """
    untrusted: dict[str, set[str]] = {}
    for table, columns in compiled.untrusted.items():
        untrusted.setdefault(table.name.casefold(), set()).update(c.casefold() for c in columns)
    found: set[str] = set()
    unresolved = {name.casefold() for name in explanation.unresolved_columns}
    for table in explanation.tables:
        base = _base(table)
        watched = untrusted.get(base)
        if not watched:
            continue
        used = {column.casefold() for column in explanation.columns.get(table, ())}
        hit = watched if "*" in used else (watched & used) | (watched & unresolved)
        found.update(f"{table}.{column}" for column in hit)
    return frozenset(found)


def touches_sensitive(explanation: Explanation, compiled: Compiled) -> frozenset[str]:
    """The tables of ``sensitive_tables`` the query reads, by the name the query used."""
    names = {entry.name.casefold() for entry in compiled.sensitive}
    return frozenset(table for table in explanation.tables if _base(table) in names)
