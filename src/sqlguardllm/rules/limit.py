"""Rule 8: bound the rows the outermost query returns."""

from __future__ import annotations

import itertools

from sqlglot import exp

# These engines drop the ORDER BY of a subquery, so a set operation is limited where it stands.
_UNORDERED_SUBQUERIES = frozenset({"athena", "presto", "trino"})


def _inexact(limit: exp.Expression) -> bool:
    """``PERCENT`` or ``WITH TIES``: the limit is not an upper bound on rows.

    sqlglot keeps both in ``limit_options`` for ``TOP`` (``Limit``) and ``FETCH``.
    """
    options = limit.args.get("limit_options")
    return isinstance(options, exp.Expression) and bool(
        options.args.get("percent") or options.args.get("with_ties")
    )


def _per_group(root: exp.Expression) -> bool:
    """ClickHouse's ``LIMIT n BY column`` bounds the rows of each group, not of the answer."""
    limit = root.args.get("limit")
    return isinstance(limit, exp.Expression) and bool(limit.args.get("expressions"))


def _literal_int(node: exp.Expression | None) -> int | None:
    literal = node.unnest() if node is not None else None
    if isinstance(literal, exp.Literal) and literal.is_int:
        return int(literal.name)
    return None


def _limit_tsql_ordered_set(root: exp.SetOperation, max_rows: int) -> exp.SetOperation:
    existing = current_limit(root)
    if existing == 0:
        # FETCH requires a positive count. SQLGlot renders LIMIT 0 as TOP 0 without an offset.
        root.set("offset", None)
        root.set("limit", exp.Limit(expression=exp.Literal.number(0)))
        return root

    count = max_rows if existing is None else min(existing, max_rows)
    if root.args.get("offset") is None:
        root.set("offset", exp.Offset(expression=exp.Literal.number(0)))
    root.set(
        "limit",
        exp.Fetch(
            direction="NEXT",
            count=exp.Literal.number(count),
            limit_options=exp.LimitOptions(rows=True),
        ),
    )
    return root


def _wrap(root: exp.Select) -> exp.Select:
    """``SELECT * FROM (root)``, in the same order, so that the limit of ``root`` keeps its meaning.

    A derived table needs a different name for each column.
    """
    names: list[str] = []
    columns: list[exp.Expression] = []
    for index, projection in enumerate(list(root.expressions), 1):
        columns.append(projection.unalias())
        if projection.is_star:
            names.append("")
            continue
        name = written = projection.alias_or_name or f"column_{index}"
        taken = {used.casefold() for used in names}
        suffixes = itertools.count(index)
        while name.casefold() in taken:
            name = f"{written}_{next(suffixes)}"
        names.append(name)
        if name != projection.alias_or_name:
            quoted = exp.to_identifier(name, quoted=True)
            projection.replace(exp.alias_(projection.unalias().copy(), quoted))

    order = root.args.get("order")
    outer: list[exp.Expression] = []
    for item in order.expressions if isinstance(order, exp.Order) else []:
        key = item.this
        position = _literal_int(key)
        if position is None and isinstance(key, exp.Column) and not key.table:
            position = next((i for i, n in enumerate(names, 1) if n == key.name), None)
        if position is None and key in columns:
            position = columns.index(key) + 1
        moved = item.copy()
        if position is not None and "" not in names[:position]:
            moved.set("this", exp.Literal.number(position))
        elif "" in names and isinstance(key, exp.Column):
            moved.set("this", exp.column(key.this.copy()))  # one of the columns of the star
        else:
            break  # ordered by something the query does not return
        outer.append(moved)

    alias = exp.TableAlias(this=exp.to_identifier("sqlguard_rows"))
    wrapped = exp.select("*").from_(exp.Subquery(this=root, alias=alias))
    return wrapped.order_by(*outer, copy=False) if outer else wrapped


def apply_limit(
    root: exp.Expression, max_rows: int | None, *, output_dialect: str
) -> exp.Expression:
    """Add, lower or replace the outermost limit."""
    if max_rows is None:
        return root
    if (
        output_dialect == "tsql"
        and isinstance(root, exp.SetOperation)
        and root.args.get("order") is not None
    ):
        # T-SQL needs ORDER BY at the outer level to order the returned rows.
        return _limit_tsql_ordered_set(root, max_rows)
    if output_dialect in _UNORDERED_SUBQUERIES and isinstance(root, exp.SetOperation):
        existing = current_limit(root)
        count = max_rows if existing is None else min(existing, max_rows)
        root.set("limit", exp.Limit(expression=exp.Literal.number(count)))
        return root
    if not isinstance(root, exp.Select) or _per_group(root):
        # UNION / INTERSECT / EXCEPT: limit the combined result, portable across dialects.
        wrapped = exp.select("*").from_(
            exp.Subquery(this=root, alias=exp.TableAlias(this=exp.to_identifier("sqlguard_rows")))
        )
        return wrapped.limit(max_rows, copy=False)

    current = root.args.get("limit")
    if current is None:
        return root.limit(max_rows, copy=False)
    if _inexact(current):
        # TOP 50 PERCENT or FETCH … WITH TIES could return more than max_rows rows.
        return _wrap(root).limit(max_rows, copy=False)
    if isinstance(current, exp.Limit):
        value = _literal_int(current.expression)
        if value is None or value > max_rows:
            current.set("expression", exp.Literal.number(max_rows))
        return root
    if isinstance(current, exp.Fetch) and not current.args.get("percent"):
        value = _literal_int(current.args.get("count"))
        if value is None or value > max_rows:
            current.set("count", exp.Literal.number(max_rows))
        return root
    # Anything else (percent limits, unknown forms): replace with a plain limit.
    root.set("limit", None)
    return root.limit(max_rows, copy=False)


def current_limit(root: exp.Expression) -> int | None:
    """The literal row limit of the outermost query, or ``None`` when it has none.

    A percentage (``TOP 50 PERCENT``) is not a row count, so it is reported as ``None``.
    """
    current = root.args.get("limit")
    if isinstance(current, exp.Expression) and (_inexact(current) or _per_group(root)):
        return None
    if isinstance(current, exp.Limit):
        return _literal_int(current.expression)
    if isinstance(current, exp.Fetch) and not current.args.get("percent"):
        return _literal_int(current.args.get("count"))
    return None
