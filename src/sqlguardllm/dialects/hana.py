"""A minimal, conservative SAP HANA dialect for sqlglot (experimental).

sqlglot has no HANA dialect. This one covers read-only queries only, and it is not a full HANA
grammar: what it does not reproduce token by token is refused by ``rules/hana.py``. It has not
been tested against a real HANA database.
"""

from __future__ import annotations

from typing import Any, ClassVar

from sqlglot import exp, generator, parser, tokens
from sqlglot.dialects.dialect import Dialect, NormalizationStrategy
from sqlglot.tokens import TokenType  # type: ignore[attr-defined]

# Aggregates and COALESCE keep their sqlglot class, which the rules rely on. Every other function
# stays as written (``exp.Anonymous``), so sqlglot can't rename it or reorder its arguments.
_TYPED_FUNCTIONS = (exp.Avg, exp.Count, exp.Max, exp.Min, exp.Sum, exp.Coalesce)


class Hana(Dialect):
    """SAP HANA: unquoted identifiers fold to upper case; ``"quoted"`` ones are exact."""

    NORMALIZATION_STRATEGY = NormalizationStrategy.UPPERCASE
    NULL_ORDERING = "nulls_are_small"
    NORMALIZE_NOT_NULL = False  # keep `IS NOT NULL` as written

    class Tokenizer(tokens.Tokenizer):
        QUOTES: ClassVar = ["'"]
        IDENTIFIERS: ClassVar = ['"']
        STRING_ESCAPES: ClassVar = ["'"]  # a backslash is an ordinary character
        HEX_STRINGS: ClassVar = [("x'", "'"), ("X'", "'")]
        NESTED_COMMENTS = False
        KEYWORDS: ClassVar = {**tokens.Tokenizer.KEYWORDS, "TOP": TokenType.TOP}

    class Parser(parser.Parser):
        FUNCTIONS: ClassVar = {cls.sql_name(): cls.from_arg_list for cls in _TYPED_FUNCTIONS}
        FUNCTION_PARSERS: ClassVar = {
            "CAST": parser.Parser.FUNCTION_PARSERS["CAST"],
            "EXTRACT": parser.Parser.FUNCTION_PARSERS["EXTRACT"],
        }

        def _negate_range(self, this: Any = None) -> Any:
            node = super()._negate_range(this)
            if isinstance(node, exp.Not):
                node.meta["infix"] = True  # written as `x NOT IN`, not `NOT x IN`
            return node

        def _parse_ordered(self, this: Any = None) -> Any:
            node = super()._parse_ordered(this)
            # Remember an explicit NULLS FIRST/LAST, to write it back as it was.
            if node is not None and self._prev and self._prev.text.upper() in ("FIRST", "LAST"):
                node.meta["nulls"] = self._prev.text.upper()
            return node

    class Generator(generator.Generator):
        NVL2_SUPPORTED = False
        TYPE_MAPPING: ClassVar = {
            **generator.Generator.TYPE_MAPPING,
            exp.DataType.Type.NCHAR: "NCHAR",
            exp.DataType.Type.NVARCHAR: "NVARCHAR",
        }

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            # Comments never reach the database: it could read them differently (nesting, hints).
            kwargs["comments"] = False
            super().__init__(*args, **kwargs)

        def not_sql(self, expression: exp.Not) -> str:
            inner = expression.this
            if not (expression.meta.get("infix") and isinstance(inner, exp.In | exp.Between)):
                return super().not_sql(expression)
            left = self.sql(inner, "this")
            return f"{left} NOT{self.sql(inner)[len(left) :]}"

        def ordered_sql(self, expression: exp.Ordered) -> str:
            desc = expression.args.get("desc")
            order = " DESC" if desc else " ASC" if desc is False else ""
            nulls = expression.meta.get("nulls")
            return f"{self.sql(expression, 'this')}{order}{f' NULLS {nulls}' if nulls else ''}"

        def select_sql(self, expression: exp.Select) -> str:
            limit = expression.args.get("limit")
            if not (isinstance(limit, exp.Limit) and limit.meta.get("top")):
                return super().select_sql(expression)
            # HANA writes TOP before DISTINCT, where sqlglot writes the hint.
            count = self.sql(limit, "expression")
            query = expression.copy()
            query.set("limit", None)
            query.set("hint", exp.Var(this=f" TOP {count}"))
            return super().select_sql(query)

        def currenttimestamp_sql(self, expression: exp.CurrentTimestamp) -> str:
            return "CURRENT_TIMESTAMP"

        def currenttime_sql(self, expression: exp.CurrentTime) -> str:
            return "CURRENT_TIME"

        def currentuser_sql(self, expression: exp.CurrentUser) -> str:
            return "CURRENT_USER"

        def currentdate_sql(self, expression: exp.CurrentDate) -> str:
            return "CURRENT_DATE"

        def datestrtodate_sql(self, expression: exp.DateStrToDate) -> str:
            # Row filter values of type date and datetime (exp.convert).
            return f"CAST({self.sql(expression, 'this')} AS DATE)"

        def timestrtotime_sql(self, expression: exp.TimeStrToTime) -> str:
            return f"CAST({self.sql(expression, 'this')} AS TIMESTAMP)"
