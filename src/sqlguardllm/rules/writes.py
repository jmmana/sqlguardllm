"""Controlled writes: one single-table INSERT, UPDATE or DELETE, checked against ``writes``.

Everything here is static and fails closed. The statement must have exactly the parts v1
understands: any other argument of the statement (``FROM``, ``OUTPUT``, ``RETURNING``, a CTE,
``LIMIT``…) and any nested query or statement is rejected, so a write can't hide inside one.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Any, cast

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from sqlguardllm._compiled import Compiled, WriteRules
from sqlguardllm._names import TableName, find, norm, table_name
from sqlguardllm.messages import violation
from sqlguardllm.result import Violation, ViolationCode, WriteCheckResult
from sqlguardllm.rules._indirect import has_loose_names, named_otherwise
from sqlguardllm.rules._whole_row import may_be_whole_row, schema_columns
from sqlguardllm.rules.functions import check_functions
from sqlguardllm.rules.row_filters import ContextError, bind
from sqlguardllm.rules.statement import WRITE_NODES, describe

_OPERATIONS: tuple[tuple[type[exp.Expression], str], ...] = (
    (exp.Insert, "insert"),
    (exp.Update, "update"),
    (exp.Delete, "delete"),
)
# The only arguments of each statement that v1 accepts; any other one that is set is rejected.
_ALLOWED_ARGS = {
    "insert": frozenset({"this", "expression"}),
    "update": frozenset({"this", "expressions", "where"}),
    "delete": frozenset({"this", "where"}),
}
_TABLE_ARGS = frozenset({"this", "db", "catalog", "alias"})
_NESTED: tuple[type[exp.Expression], ...] = (
    exp.Select,
    exp.Subquery,
    exp.Union,
    exp.Intersect,
    exp.Except,
    exp.With,
    exp.Lock,
    *WRITE_NODES,
)


def _present(value: Any) -> bool:
    return value is not None and value is not False and not (isinstance(value, list) and not value)


def _first_line(exc: Exception) -> str:
    text = str(exc).strip().splitlines()
    return (text[0] if text else type(exc).__name__)[:200]


def _conjuncts(condition: exp.Expression) -> Iterator[exp.Expression]:
    if isinstance(condition, exp.And):
        yield from _conjuncts(condition.this)
        yield from _conjuncts(condition.expression)
    elif isinstance(condition, exp.Paren):
        yield from _conjuncts(condition.this)
    else:
        yield condition


def _equalities(
    condition: exp.Expression, dialect: Any
) -> list[tuple[str, exp.Identifier, exp.Expression]] | None:
    """``column = value`` pairs of a bound filter, or ``None`` when it is anything else."""
    pairs: list[tuple[str, exp.Identifier, exp.Expression]] = []
    for part in _conjuncts(condition):
        if not isinstance(part, exp.EQ):
            return None
        column, value = part.this, part.expression
        if not isinstance(column, exp.Column):
            column, value = value, column
        if (
            not isinstance(column, exp.Column)
            or column.table
            or not isinstance(column.this, exp.Identifier)
            or value.find(exp.Column, exp.Select, exp.Subquery) is not None
        ):
            return None
        pairs.append((norm(column.this, dialect), column.this, value))
    return pairs or None


def check_write_statement(
    sql: str, compiled: Compiled, context: Any, *, pretty: bool = False
) -> WriteCheckResult:
    """Validate ``sql`` as a controlled write and return it with the row filters applied.

    Never raises on untrusted input: any unexpected failure is returned as a rejection.
    """
    try:
        return _check_write(sql, compiled, context, pretty=pretty)
    except Exception:
        writes = compiled.writes
        detail = "the statement could not be analyzed"
        return WriteCheckResult(
            ok=False,
            operation=None,
            table=None,
            max_rows=writes.max_rows if writes is not None else None,
            violations=(violation(ViolationCode.WRITE_NOT_ALLOWED, detail, compiled.language),),
        )


def _check_write(
    sql: str, compiled: Compiled, context: Any, *, pretty: bool = False
) -> WriteCheckResult:
    lang = compiled.language
    writes = compiled.writes
    dialect = compiled.dialect

    def reject(
        problems: list[Violation], operation: str | None = None, table: TableName | None = None
    ) -> WriteCheckResult:
        unique = tuple({(v.code, v.detail): v for v in problems}.values())
        return WriteCheckResult(
            ok=False,
            operation=operation,
            table=str(table) if table is not None else None,
            max_rows=writes.max_rows if writes is not None else None,
            violations=unique,
        )

    def not_allowed(detail: str) -> Violation:
        return violation(ViolationCode.WRITE_NOT_ALLOWED, detail, lang)

    if writes is None:
        return reject([not_allowed("writes are not enabled in the policy")])

    try:
        parsed = sqlglot.parse(sql, read=compiled.dialect_name)
    except (SqlglotError, TypeError, ValueError, RecursionError) as exc:
        return reject([violation(ViolationCode.PARSE_ERROR, _first_line(exc), lang)])
    statements = [cast(exp.Expression, s) for s in parsed if s is not None]
    if not statements:
        return reject([violation(ViolationCode.EMPTY_STATEMENT, "", lang)])
    if len(statements) > 1:
        detail = f"{len(statements)} statements"
        return reject([violation(ViolationCode.MULTIPLE_STATEMENTS, detail, lang)])

    root = statements[0]
    operation = next((name for node, name in _OPERATIONS if type(root) is node), None)
    if operation is None:
        return reject([not_allowed(f"{describe(root)} is not an INSERT, UPDATE or DELETE")])
    label = operation.upper()

    # Shape: nothing but the parts v1 understands, and nothing nested.
    problems: list[Violation] = []
    for key, value in root.args.items():
        if key not in _ALLOWED_ARGS[operation] and _present(value):
            problems.append(not_allowed(f"{label} with {key.upper()}"))
    for node in root.walk():
        if node is not root and isinstance(node, _NESTED):
            what = describe(node) if isinstance(node, WRITE_NODES) else "a subquery or CTE"
            problems.append(not_allowed(f"{label} containing {what}"))
    if problems:
        return reject(problems, operation)

    schema = root.this if operation == "insert" else None
    target = schema.this if isinstance(schema, exp.Schema) else root.this
    if operation == "insert" and (not isinstance(schema, exp.Schema) or not schema.expressions):
        return reject([not_allowed("INSERT needs an explicit column list")], operation)
    if (
        not isinstance(target, exp.Table)
        or not isinstance(target.this, exp.Identifier)
        or any(key not in _TABLE_ARGS and _present(value) for key, value in target.args.items())
    ):
        return reject([not_allowed(f"{label} target is not a plain table")], operation)

    name = table_name(target, dialect)
    entry = find(writes.tables.keys(), name, compiled.default_schema)
    rules: WriteRules | None = writes.tables[entry] if entry is not None else None
    permitted = (
        rules is not None
        and {
            "insert": rules.insert,
            "update": bool(rules.update),
            "delete": rules.delete,
        }[operation]
    )
    if rules is None or not permitted:
        return reject([not_allowed(f"{label} on {name}")], operation, name)
    if compiled.tables is not None and find(compiled.tables, name, compiled.default_schema) is None:
        return reject(
            [violation(ViolationCode.TABLE_NOT_ALLOWED, str(name), lang)], operation, name
        )

    qualifiers = {name.name}
    if target.alias:
        qualifiers.add(norm(target.alias, dialect))

    row_filter = find(compiled.filters.keys(), name, compiled.default_schema)
    filter_columns: frozenset[str] = frozenset()
    if row_filter is not None:
        filter_columns = frozenset(
            norm(column.this, dialect)
            for column in compiled.filters[row_filter].condition.find_all(exp.Column)
            if isinstance(column.this, exp.Identifier)
        )

    for other in root.find_all(exp.Table):
        if other is not target:
            problems.append(not_allowed(f"{label} references another table: {other.sql()[:60]}"))
    for dotted in root.find_all(exp.Dot):
        if not isinstance(dotted.this, exp.Column):
            problems.append(not_allowed(f"field access on {dotted.this.sql()[:40]} is not allowed"))

    def protected(column: str) -> bool:
        maps: tuple[Mapping[TableName, Any], ...] = (compiled.hidden, compiled.masked)
        for mapping in maps:
            key = find(mapping.keys(), name, compiled.default_schema)
            if key is not None and column.casefold() in {c.casefold() for c in mapping[key]}:
                return True
        return False

    def hidden(column: str) -> Violation:
        return violation(ViolationCode.HIDDEN_COLUMN, f"{name}.{column}", lang)

    def guarded() -> dict[str, tuple[TableName, frozenset[str]]]:
        columns = frozenset(
            column.casefold()
            for mapping in (compiled.hidden, compiled.masked)
            for key in [find(mapping.keys(), name, compiled.default_schema)]
            if key is not None
            for column in mapping[key]
        )
        return dict.fromkeys(qualifiers, (name, columns)) if columns else {}

    sources = dict.fromkeys(qualifiers, target)
    visible = guarded()
    loose_policy = has_loose_names(compiled)

    for ref in root.find_all(exp.Column):
        other_name = named_otherwise(ref, sources, compiled, loose_policy) if visible else None
        reached = other_name.reached(visible, visible) if other_name is not None else []
        problems += [violation(ViolationCode.HIDDEN_COLUMN, found, lang) for found in reached[:1]]
        if (
            not isinstance(ref.this, exp.Identifier)
            or ref.args.get("db")
            or ref.args.get("catalog")
            or (ref.table and norm(ref.args["table"], dialect) not in qualifiers)
        ):
            problems.append(not_allowed(f"the ref {ref.sql()[:60]} is not in {name}"))
        elif (
            not ref.table
            and norm(ref.this, dialect) in qualifiers
            and may_be_whole_row(
                norm(ref.this, dialect),
                compiled.dialect_name,
                schema_columns(compiled.schema, name, compiled.default_schema),
                table=name.name,
            )
        ):
            problems.append(
                not_allowed(f"a whole-row reference to {name} ({ref.sql()[:60]}) is not allowed")
            )
        elif operation == "insert":
            problems.append(not_allowed("INSERT values can't reference columns"))
        elif protected(norm(ref.this, dialect)):
            problems.append(hidden(norm(ref.this, dialect)))

    insert_names: list[str] = []
    rows: list[exp.Expression] = []
    if operation == "update":
        for assignment in root.expressions:
            assigned = assignment.this if isinstance(assignment, exp.EQ) else None
            if not isinstance(assigned, exp.Column) or not isinstance(
                assigned.this, exp.Identifier
            ):
                problems.append(not_allowed("UPDATE with an unsupported SET"))
                continue
            column_name = norm(assigned.this, dialect)
            if column_name in filter_columns:
                problems.append(
                    not_allowed(
                        f"UPDATE can't SET {name}.{column_name}: the row filter depends on it"
                    )
                )
            elif column_name not in rules.update:
                detail = f"{name}.{column_name}"
                problems.append(violation(ViolationCode.WRITE_COLUMN_NOT_ALLOWED, detail, lang))
    elif operation == "insert" and isinstance(schema, exp.Schema):
        for identifier in schema.expressions:
            if not isinstance(identifier, exp.Identifier):
                problems.append(not_allowed("INSERT with an unsupported column list"))
                continue
            insert_names.append(norm(identifier, dialect))
            if protected(insert_names[-1]):
                problems.append(hidden(insert_names[-1]))
        values = root.args.get("expression")
        rows = list(values.expressions) if isinstance(values, exp.Values) else []
        if not rows or not all(
            isinstance(row, exp.Tuple) and len(row.expressions) == len(insert_names) for row in rows
        ):
            problems.append(not_allowed("INSERT supports only VALUES rows that match its columns"))
        elif len(rows) > writes.max_rows:
            problems.append(violation(ViolationCode.TOO_MANY_ROWS, str(len(rows)), lang))
    if operation != "insert" and writes.require_where:
        where_clause = root.args.get("where")
        if not _present(where_clause):
            problems.append(violation(ViolationCode.MISSING_WHERE, label, lang))
        elif not isinstance(where_clause, exp.Expression) or where_clause.find(exp.Column) is None:
            detail = f"{label} WHERE references no column of {name}"
            problems.append(violation(ViolationCode.MISSING_WHERE, detail, lang))
    problems += check_functions(root, compiled)
    if problems:
        return reject(problems, operation, name)

    applied: list[str] = []
    if row_filter is not None:
        try:
            condition = bind(compiled.filters[row_filter], context)
        except ContextError as problem:
            return reject([violation(problem.code, problem.detail, lang)], operation, name)
        if operation == "insert":
            pairs = _equalities(condition, dialect)
            if pairs is None or not isinstance(schema, exp.Schema):
                detail = f"the row filter for {name} can't be enforced on INSERT"
                return reject([not_allowed(detail)], operation, name)
            wrong: list[Violation] = []
            for key_name, identifier, value in pairs:
                expected = value.sql(dialect=compiled.dialect_name)
                if key_name in insert_names:
                    index = insert_names.index(key_name)
                    if any(
                        row.expressions[index].sql(dialect=compiled.dialect_name) != expected
                        for row in rows
                    ):
                        wrong.append(not_allowed(f"{name}.{key_name} must match the row filter"))
                else:
                    insert_names.append(key_name)
                    schema.set("expressions", [*schema.expressions, identifier.copy()])
                    for row in rows:
                        row.set("expressions", [*row.expressions, value.copy()])
            if wrong:
                return reject(wrong, operation, name)
        else:
            where = root.args.get("where")
            combined: exp.Expression = (
                exp.And(
                    this=exp.Paren(this=where.this.copy()),
                    expression=exp.Paren(this=condition.copy()),
                )
                if where is not None
                else condition.copy()
            )
            root.set("where", exp.Where(this=combined))
        applied.append(f"{name}: {condition.sql(dialect=compiled.dialect_name)}")

    return WriteCheckResult(
        ok=True,
        sql=root.sql(dialect=compiled.output_dialect_name, pretty=pretty),
        operation=operation,
        table=str(name),
        max_rows=writes.max_rows,
        applied_filters=tuple(applied),
    )
