"""The T-SQL that sqlglot reads but writes in words SQL Server does not know."""

from __future__ import annotations

from sqlglot import exp
from sqlglot.dialects.tsql import TSQL
from sqlglot.generators.tsql import TSQLGenerator


class SqlguardTSQL(TSQL):
    """sqlglot's T-SQL, only used to write the SQL to run."""

    class Generator(TSQLGenerator):
        def approxdistinct_sql(self, expression: exp.ApproxDistinct) -> str:
            return str(self.func("APPROX_COUNT_DISTINCT", expression.this))

        def date_sql(self, expression: exp.Date) -> str:
            """The ODBC literal ``{d '2026-01-01'}``."""
            return f"CAST({self.sql(expression, 'this')} AS DATE)"

        def timestamp_sql(self, expression: exp.Timestamp) -> str:
            """The ODBC literal ``{ts '2026-01-01 10:00:00'}``."""
            return f"CAST({self.sql(expression, 'this')} AS DATETIME2)"
