"""A conservative SAP HANA dialect for sqlglot.

sqlglot has no HANA dialect. This one covers read-only queries only, and it is not a full HANA
grammar: what it does not reproduce token by token is refused by ``rules/hana.py``. Checked against
SAP HANA 2.0, express edition (``tests/engines/test_hana_engines.py``).
"""

from __future__ import annotations

from typing import Any, ClassVar

from sqlglot import exp, generator, parser, tokens
from sqlglot.dialects.dialect import Dialect, NormalizationStrategy
from sqlglot.tokens import TokenType  # type: ignore[attr-defined]

# Aggregates and COALESCE keep their sqlglot class, which the rules rely on. Every other function
# stays as written (``exp.Anonymous``), so sqlglot can't rename it or reorder its arguments.
_TYPED_FUNCTIONS = (exp.Avg, exp.Count, exp.Max, exp.Min, exp.Sum, exp.Coalesce)
# The words between the arguments of the regular expression functions, in their order.
_REGEXPR_WORDS = ("FLAG", "IN", "WITH", "FROM", "OCCURRENCE", "GROUP")
_REGEXPR_FUNCTIONS = (
    "LOCATE_REGEXPR",
    "OCCURRENCES_REGEXPR",
    "REPLACE_REGEXPR",
    "SUBSTR_REGEXPR",
    "SUBSTRING_REGEXPR",
)


def _call(name: str, words: list[str], arguments: list[Any]) -> exp.Anonymous:
    """A call whose arguments are set apart by words; ``words[i]`` goes before ``arguments[i]``."""
    node = exp.Anonymous(this=name, expressions=arguments)
    node.meta["words"] = words
    return node


def _regexpr(name: str) -> Any:
    def parse(self: Any) -> exp.Anonymous:
        words, arguments = [""], [self._parse_bitwise()]
        for word in _REGEXPR_WORDS:
            if self._match_text_seq(word):
                words.append(word)
                arguments.append(self._parse_bitwise())
        return _call(name, words, arguments)

    return parse


def _trim(self: Any) -> exp.Anonymous:
    """``TRIM(x)``, ``TRIM(LEADING '0' FROM x)`` and ``TRIM('0' FROM x)``."""
    side = next((w for w in ("LEADING", "TRAILING", "BOTH") if self._match_text_seq(w)), "")
    first = self._parse_bitwise()
    if self._match_text_seq("FROM"):
        return _call("TRIM", [side, "FROM"], [first, self._parse_bitwise()])
    return _call("TRIM", [side], [first])


def _like_regexpr(self: Any, this: Any) -> exp.RegexpLike:
    pattern = self._parse_bitwise()
    flag = self._parse_string() if self._match_text_seq("FLAG") else None
    return exp.RegexpLike(this=this, expression=pattern, flag=flag)


def _typed_literal(self: Any, this: Any, to: Any) -> exp.Cast:
    """``DATE'2026-01-31'``, written back as it was."""
    node = exp.Cast(this=this, to=to)
    node.meta["literal"] = True
    return node


_INFIX = (exp.In, exp.Between, exp.RegexpLike)  # written `x NOT IN (..)`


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
        KEYWORDS: ClassVar = {
            **tokens.Tokenizer.KEYWORDS,
            "TOP": TokenType.TOP,
            "MINUS": TokenType.EXCEPT,
            "LIKE_REGEXPR": TokenType.RLIKE,
            # Types sqlglot has no name for: two that HANA lacks stand for them.
            "REAL": TokenType.UDOUBLE,
            "SECONDDATE": TokenType.SMALLDATETIME,
        }

    class Parser(parser.Parser):
        FUNCTIONS: ClassVar = {cls.sql_name(): cls.from_arg_list for cls in _TYPED_FUNCTIONS}
        FUNCTION_PARSERS: ClassVar = {
            "CAST": parser.Parser.FUNCTION_PARSERS["CAST"],
            "EXTRACT": parser.Parser.FUNCTION_PARSERS["EXTRACT"],
            "TRIM": _trim,
            **{name: _regexpr(name) for name in _REGEXPR_FUNCTIONS},
        }
        RANGE_PARSERS: ClassVar = {**parser.Parser.RANGE_PARSERS, TokenType.RLIKE: _like_regexpr}
        TYPE_LITERAL_PARSERS: ClassVar = {
            exp.DataType.Type.DATE: _typed_literal,
            exp.DataType.Type.TIME: _typed_literal,
            exp.DataType.Type.TIMESTAMP: _typed_literal,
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
            exp.DataType.Type.UDOUBLE: "REAL",
            exp.DataType.Type.SMALLDATETIME: "SECONDDATE",
        }

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            # Comments never reach the database: it could read them differently (nesting, hints).
            kwargs["comments"] = False
            super().__init__(*args, **kwargs)

        def not_sql(self, expression: exp.Not) -> str:
            inner = expression.this
            if not (expression.meta.get("infix") and isinstance(inner, _INFIX)):
                return super().not_sql(expression)
            left = self.sql(inner, "this")
            return f"{left} NOT{self.sql(inner)[len(left) :]}"

        def anonymous_sql(self, expression: exp.Anonymous) -> str:
            words = expression.meta.get("words")
            if not words:
                return super().anonymous_sql(expression)
            arguments = zip(words, expression.expressions, strict=True)
            inside = " ".join(f"{word} {self.sql(value)}".strip() for word, value in arguments)
            return f"{expression.name}({inside})"

        def cast_sql(self, expression: exp.Cast, safe_prefix: str | None = None) -> str:
            if expression.meta.get("literal"):
                return f"{self.sql(expression, 'to')}{self.sql(expression, 'this')}"
            return super().cast_sql(expression, safe_prefix)

        def regexplike_sql(self, expression: exp.RegexpLike) -> str:
            flag = self.sql(expression, "flag")
            text = self.binary(expression, "LIKE_REGEXPR")
            return f"{text} FLAG {flag}" if flag else text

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
