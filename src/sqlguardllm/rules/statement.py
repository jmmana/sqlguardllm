"""Rules 2 and 3: one statement, a query root, and no write anywhere in the tree."""

from __future__ import annotations

from sqlglot import exp

from sqlguardllm.messages import violation
from sqlguardllm.result import Violation, ViolationCode

_WRITE_NODE_NAMES = (
    "Insert",
    "Update",
    "Delete",
    "Merge",
    "Into",
    "Create",
    "Drop",
    "Alter",
    "AlterTable",
    "TruncateTable",
    "Copy",
    "Grant",
    "Revoke",
    "Command",
    "Execute",
    "Attach",
    "Detach",
    "Pragma",
    "Set",
    "Use",
    "Transaction",
    "Commit",
    "Rollback",
    "Kill",
    "LoadData",
    "Refresh",
    "Cache",
    "Uncache",
    "Analyze",
)

WRITE_NODES: tuple[type[exp.Expression], ...] = tuple(
    node
    for node in (getattr(exp, name, None) for name in _WRITE_NODE_NAMES)
    if isinstance(node, type) and issubclass(node, exp.Expression)
)

QUERY_ROOTS: tuple[type[exp.Expression], ...] = (exp.Select, exp.Union, exp.Intersect, exp.Except)

# SQL Server hints that take update or exclusive locks, or keep shared ones to the end.
_LOCK_HINTS = frozenset(
    {"HOLDLOCK", "REPEATABLEREAD", "SERIALIZABLE", "TABLOCKX", "UPDLOCK", "XLOCK"}
)


def _unwrap(node: exp.Expression) -> exp.Expression:
    while isinstance(node, (exp.Subquery, exp.Paren)) and isinstance(node.this, exp.Expression):
        node = node.this
    return node


def _query_of(statement: exp.Expression) -> exp.Expression:
    """The query without its parentheses, keeping what is written after them.

    ``(SELECT name FROM t) ORDER BY name LIMIT 1`` orders and limits the query inside.
    """
    node = statement
    while isinstance(node, (exp.Subquery, exp.Paren)) and isinstance(node.this, exp.Expression):
        outside = {key: value for key, value in node.args.items() if key != "this" and value}
        if outside:
            query = exp.select("*").from_(
                exp.Subquery(
                    this=_query_of(node.this),
                    alias=exp.TableAlias(this=exp.to_identifier("sqlguard_query")),
                )
            )
            for key, value in outside.items():
                query.set(key, value)
            return query
        node = node.this
    return node


def describe(node: exp.Expression) -> str:
    """A short, readable name for a statement or node (``DELETE``, ``SELECT ... INTO``)."""
    if isinstance(node, exp.Command):
        return str(node.this).upper()
    if isinstance(node, exp.Into):
        return "SELECT ... INTO"
    name = type(node).__name__
    return {"TruncateTable": "TRUNCATE", "LoadData": "LOAD DATA"}.get(name, name.upper())


def _locks(hint: exp.WithTableHint) -> bool:
    """Whether a SQL Server table hint holds locks, as ``FOR UPDATE`` does elsewhere."""
    return any(item.name.upper() in _LOCK_HINTS for item in hint.expressions)


def check_statements(
    statements: list[exp.Expression], language: str
) -> tuple[exp.Expression | None, list[Violation]]:
    """Validate the statements; return the query root when there is exactly one valid query."""
    violations: list[Violation] = []
    if not statements:
        return None, [violation(ViolationCode.EMPTY_STATEMENT, "", language)]
    if len(statements) > 1:
        violations.append(
            violation(ViolationCode.MULTIPLE_STATEMENTS, f"{len(statements)} statements", language)
        )

    for statement in statements:
        root = _unwrap(statement)
        if not isinstance(root, QUERY_ROOTS):
            violations.append(violation(ViolationCode.NOT_A_QUERY, describe(root), language))
        for node in statement.walk():
            if node is root:
                continue
            if isinstance(node, exp.Lock):
                violations.append(
                    violation(ViolationCode.ROW_LOCK, node.sql()[:60] or "FOR UPDATE", language)
                )
            elif isinstance(node, exp.WithTableHint) and _locks(node):
                violations.append(violation(ViolationCode.ROW_LOCK, node.sql()[:60], language))
            elif isinstance(node, WRITE_NODES):
                violations.append(
                    violation(ViolationCode.WRITE_OPERATION, describe(node), language)
                )

    if violations:
        return None, violations
    return _query_of(statements[0]), []
