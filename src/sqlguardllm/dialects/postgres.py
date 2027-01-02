"""The parameters that sqlglot reads in PostgreSQL but writes in another way."""

from __future__ import annotations

from sqlglot import exp
from sqlglot.dialects.postgres import Postgres
from sqlglot.generators.postgres import PostgresGenerator

_AT = "sqlguard_at"


def keep_at_names(sql: str, root: exp.Expression) -> None:
    """Remember the ``@p0`` of ``sql``, which is a parameter of Npgsql or ``ABS(p0)``.

    The rules see it as a read of the column ``p0``, the stricter of the two. It is written back
    as it came, which is right for both.
    """
    for name in root.find_all(exp.Identifier):
        start = name.meta.get("start")
        if not start or name.args.get("quoted") or sql[start - 1] != "@":
            continue
        operator = name.find_ancestor(exp.Abs)  # ``@a + b`` is ``@(a + b)``
        if operator is not None:
            operator.meta[_AT] = name.name


class SqlguardPostgres(Postgres):
    """sqlglot's PostgreSQL, only used to write the SQL to run."""

    class Generator(PostgresGenerator):
        def abs_sql(self, expression: exp.Abs) -> str:
            value = self.sql(expression, "this")
            name = expression.meta.get(_AT)
            # A masked column is no longer the name that was written.
            return f"@{value}" if name and value.startswith(name) else f"ABS({value})"

        def placeholder_sql(self, expression: exp.Placeholder) -> str:
            """``:id`` stays ``:id``. sqlglot writes ``%(id)s``, which not every driver knows."""
            name = expression.this
            return f":{name}" if isinstance(name, str) else str(super().placeholder_sql(expression))
