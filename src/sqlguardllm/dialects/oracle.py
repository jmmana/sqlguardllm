"""Oracle's ``LATERAL`` and ``APPLY``, which sqlglot writes in a way that Oracle does not read.

Oracle takes no ``AS`` before a table alias and has no ``INNER JOIN LATERAL`` without ``ON``.
Checked against Oracle Database 23.26 (Free).
"""

from __future__ import annotations

from sqlglot import exp
from sqlglot.dialects.oracle import Oracle
from sqlglot.generators.oracle import OracleGenerator


class SqlguardOracle(Oracle):
    """sqlglot's Oracle, only used to write the SQL to run."""

    class Generator(OracleGenerator):
        def lateral_sql(self, expression: exp.Lateral) -> str:
            if expression.args.get("view") or expression.args.get("ordinality"):
                return str(super().lateral_sql(expression))
            alias = self.sql(expression, "alias")
            cross = expression.args.get("cross_apply")
            word = "LATERAL" if cross is None else "CROSS APPLY" if cross else "OUTER APPLY"
            return f"{word} {self.sql(expression, 'this')}{f' {alias}' if alias else ''}"
