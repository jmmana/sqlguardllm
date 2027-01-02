"""Extra checks for SAP HANA, where sqlglot has no dialect of its own to lean on.

Run on a query that already passed the statement rule, before every other rule:

1. **Round trip.** The tree, written back, must be the same tokens the model wrote. A clause
   sqlglot drops, renames or reorders means the query was not understood.
2. **Node allowlist.** Only the constructs listed here, with only the parts listed here.
3. **Functions.** In ``denylist`` mode only the built-ins in ``SAFE_FUNCTIONS``: a HANA scalar
   function written by a user can read any table with the rights of its owner.
4. **Identifiers.** Rewritten as quoted upper-case names (what HANA would resolve them to), so
   every later rule, and the database, see the same name.
5. **Row sources.** No ``SYS`` views, no monitoring views, and no alias or CTE name that could
   stand for two different things.
"""

from __future__ import annotations

import re
from typing import Any, cast

from sqlglot import exp
from sqlglot.tokens import Token, TokenType  # type: ignore[attr-defined]

from sqlguardllm._compiled import Compiled
from sqlguardllm._names import TableName, norm, table_name
from sqlguardllm.messages import violation
from sqlguardllm.result import Violation, ViolationCode
from sqlguardllm.rules.functions import function_names

SAFE_FUNCTIONS = frozenset(
    [
        # numeric
        "abs", "acos", "asin", "atan", "atan2", "bitand", "bitnot", "bitor", "bitxor", "ceil",
        "ceiling", "cos", "cosh", "cot", "exp", "floor", "greatest", "least", "ln", "log", "mod",
        "ndiv0", "power", "rand", "round", "sign", "sin", "sinh", "sqrt", "tan", "tanh",
        # text
        "ascii", "char", "concat", "contains", "initcap", "instr", "lcase", "left", "length",
        "locate", "locate_regexpr", "lower", "lpad", "ltrim", "nchar", "occurrences_regexpr",
        "replace", "replace_regexpr", "right", "rpad", "rtrim", "soundex", "substr",
        "substr_after", "substr_before", "substr_regexpr", "substring", "substring_regexpr",
        "trim", "ucase", "unicode", "upper",
        # conversion
        "bintohex", "bintostr", "hextobin", "strtobin", "to_alphanum", "to_bigint", "to_binary",
        "to_boolean", "to_char", "to_decimal", "to_double", "to_int", "to_integer", "to_nchar",
        "to_nvarchar", "to_real", "to_smalldecimal", "to_smallint", "to_tinyint", "to_varchar",
        # date and time
        "add_days", "add_months", "add_months_last", "add_nano100", "add_seconds", "add_years",
        "dayname", "dayofmonth", "dayofyear", "days_between", "hour", "isoweek", "last_day",
        "minute", "month", "monthname", "months_between", "nano100_between", "next_day", "now",
        "quarter", "second", "seconds_between", "series_round", "to_date", "to_dats",
        "to_seconddate", "to_time", "to_timestamp",
        "week", "weekday", "year", "years_between",
        # nulls
        "coalesce", "ifnull", "map", "nullif",
        # aggregates and windows
        "avg", "corr", "corr_spearman", "count", "cume_dist", "dense_rank", "first_value",
        "grouping", "grouping_id", "lag", "last_value", "lead",
        "max", "median", "min", "nth_value", "ntile", "percent_rank", "percentile_cont",
        "percentile_disc", "rank", "row_number",
        "stddev", "stddev_pop", "stddev_samp", "string_agg", "sum", "var", "var_pop", "var_samp",
    ]
)  # fmt: skip
# Written without parentheses. sqlglot reads them as columns, so they are set apart here.
_NILADIC = frozenset(
    {
        "CURRENT_DATE", "CURRENT_SCHEMA", "CURRENT_TIME", "CURRENT_TIMESTAMP", "CURRENT_USER",
        "CURRENT_UTCDATE", "CURRENT_UTCTIME", "CURRENT_UTCTIMESTAMP", "SESSION_USER",
    }
)  # fmt: skip

_QUERY = {"with_", "expressions", "from_", "joins", "where", "group", "having", "order"}
_PAGE = {"limit", "offset", "distinct"}
_SET = {"this", "expression", "distinct", "with_", "order", "limit", "offset"}
_BINARY = {"this", "expression"}

# Node class -> the arguments it may carry. Exact classes: a subclass is not covered.
_NODES: dict[type[exp.Expression], set[str]] = {
    exp.Select: _QUERY | _PAGE,
    exp.Union: _SET,
    exp.Intersect: _SET,
    exp.Except: _SET,
    exp.With: {"expressions"},
    exp.CTE: {"this", "alias"},
    exp.Subquery: {"this", "alias"},
    exp.From: {"this"},
    exp.Join: {"this", "on", "using", "side", "kind"},
    exp.Where: {"this"},
    exp.Lateral: {"this", "alias"},
    exp.Group: {"expressions", "cube", "grouping_sets", "rollup"},
    exp.Cube: {"expressions"},
    exp.GroupingSets: {"expressions"},
    exp.Rollup: {"expressions"},
    exp.Having: {"this"},
    exp.Order: {"this", "expressions"},
    exp.Ordered: {"this", "desc", "nulls_first"},
    exp.Limit: {"expression"},
    exp.Offset: {"expression"},
    exp.Distinct: {"expressions"},
    exp.Table: {"this", "db", "alias"},
    exp.TableAlias: {"this", "columns"},
    exp.Column: {"this", "table", "db"},
    exp.Identifier: {"this", "quoted"},
    exp.Star: set(),
    exp.Alias: {"this", "alias"},
    exp.Literal: {"this", "is_string"},
    exp.National: {"this"},
    exp.HexString: {"this"},
    exp.Null: set(),
    exp.Boolean: {"this"},
    exp.Placeholder: {"this"},
    exp.Var: {"this"},
    exp.Paren: {"this"},
    exp.Tuple: {"expressions"},
    exp.And: _BINARY,
    exp.Or: _BINARY,
    exp.Not: {"this"},
    exp.Neg: {"this"},
    exp.EQ: _BINARY,
    exp.NEQ: _BINARY,
    exp.GT: _BINARY,
    exp.GTE: _BINARY,
    exp.LT: _BINARY,
    exp.LTE: _BINARY,
    exp.Is: _BINARY | {"negate"},
    exp.Add: _BINARY,
    exp.Sub: _BINARY,
    exp.Mul: _BINARY,
    exp.Div: _BINARY | {"typed", "safe"},
    exp.DPipe: _BINARY | {"safe"},
    exp.In: {"this", "expressions", "query"},
    exp.Between: {"this", "low", "high"},
    exp.Like: _BINARY | {"negate"},
    exp.RegexpLike: _BINARY | {"flag"},
    exp.Escape: _BINARY,
    exp.Exists: {"this"},
    exp.Any: {"this"},
    exp.All: {"this"},
    exp.Case: {"this", "ifs", "default"},
    exp.If: {"this", "true"},
    exp.Cast: {"this", "to"},
    exp.DataType: {"this", "expressions", "nested"},
    exp.DataTypeParam: {"this"},
    exp.Extract: _BINARY,
    exp.Window: {"this", "partition_by", "order", "spec", "over"},
    exp.WithinGroup: _BINARY,
    exp.WindowSpec: {"kind", "start", "start_side", "end", "end_side"},
    exp.Anonymous: {"this", "expressions"},
    exp.Count: {"this", "expressions", "big_int"},
    exp.Sum: {"this"},
    exp.Avg: {"this"},
    exp.Min: {"this", "expressions"},
    exp.Max: {"this", "expressions"},
    exp.Coalesce: {"this", "expressions"},
    exp.CurrentDate: set(),
    exp.CurrentSchema: set(),
    exp.CurrentTime: set(),
    exp.CurrentTimestamp: set(),
    exp.CurrentUser: set(),
}
_TYPES = frozenset(
    {
        "BIGINT", "BOOLEAN", "CHAR", "DATE", "DECIMAL", "DOUBLE", "FLOAT", "INT", "NCHAR",
        "NVARCHAR", "SMALLDATETIME", "SMALLINT", "TIME", "TIMESTAMP", "TINYINT", "UDOUBLE",
        "VARCHAR",
    }
)  # fmt: skip
_DATE_PARTS = frozenset({"YEAR", "MONTH", "DAY", "HOUR", "MINUTE", "SECOND"})
_UNQUOTED = re.compile(r"[A-Za-z_#][A-Za-z0-9_#$]*")
# Same meaning in HANA, written differently by sqlglot.
_SAME_TOKEN = {"INTEGER": "INT", "!=": "<>", "MINUS": "EXCEPT"}
# Words that may be written or left out without changing the query.
_OPTIONAL = frozenset({"AS", "INNER", "OUTER", ";"})
_QUOTED_TOKENS = frozenset(
    {
        TokenType.STRING,
        TokenType.NATIONAL_STRING,
        TokenType.HEX_STRING,
        TokenType.IDENTIFIER,
    }
)


def _canonical(tokens: list[Token]) -> list[tuple[str, str]]:
    found = []
    for token in tokens:
        if token.token_type in _QUOTED_TOKENS:
            found.append((token.token_type.name, token.text))
            continue
        text = " ".join(token.text.upper().split())  # `GROUP  BY` is one token
        if text not in _OPTIONAL:
            found.append(("", _SAME_TOKEN.get(text, text)))
    return found


def _round_trip(sql: str, root: exp.Expression, compiled: Compiled) -> str | None:
    """The first place where the tree written back differs from ``sql``."""
    written = _canonical(compiled.dialect.tokenize(sql))
    again = _canonical(compiled.dialect.tokenize(root.sql(dialect=compiled.dialect_name)))
    if written == again:
        return None
    for index, token in enumerate(written):
        if index >= len(again) or again[index] != token:
            return token[1][:40]
    return "end of query"


def _selects_all(star: exp.Star) -> bool:
    """``SELECT *``, ``SELECT t.*`` and ``COUNT(*)``."""
    parent = star.parent
    if isinstance(parent, exp.Column):
        return isinstance(parent.parent, exp.Select)
    return isinstance(parent, exp.Select | exp.Count)


def _bad_count(node: exp.Expression) -> bool:
    """TOP, LIMIT and OFFSET take a whole number written in the query."""
    value = node.args.get("expression")
    return not (isinstance(value, exp.Literal) and value.is_int)


def _problem(node: exp.Expression) -> str | None:
    """Why ``node`` is outside the supported subset, or ``None``."""
    allowed = _NODES.get(type(node))
    if allowed is None:
        return type(node).__name__.upper()
    extra = sorted(
        key
        for key, value in node.args.items()
        if key not in allowed and value not in (None, False) and value != []
    )
    if extra:
        return f"{type(node).__name__.upper()} {extra[0].strip('_')}"
    if isinstance(node, exp.Select) and not node.expressions:
        return "SELECT without columns"
    if isinstance(node, exp.Limit | exp.Offset) and _bad_count(node):
        return "TOP, LIMIT and OFFSET need a whole number"
    if isinstance(node, exp.DataType) and node.this.value.upper() not in _TYPES:
        return f"type {node.this.value}"
    if (
        isinstance(node, exp.TableAlias)
        and node.args.get("columns")
        and not isinstance(node.parent, exp.CTE)
    ):
        return "column names in a table alias"
    if isinstance(node, exp.With) and node.parent is not None and node.parent.parent is not None:
        return "WITH inside a subquery"
    # A bare word anywhere but EXTRACT could be a column no other rule sees.
    if isinstance(node, exp.Var) and not (
        isinstance(node.parent, exp.Extract) and node.this.upper() in _DATE_PARTS
    ):
        return "bare word"
    if isinstance(node, exp.Subquery) and not isinstance(node.this, exp.Query):
        return "parentheses around a table"
    if isinstance(node, exp.Lateral) and not isinstance(node.this, exp.Subquery):
        return "LATERAL without a subquery"
    if isinstance(node, exp.Star) and not _selects_all(node):
        return "* inside an expression"  # CONTAINS(*, 'x') searches every column
    if isinstance(node, exp.Identifier):
        name = node.this
        if not name or any(ord(char) < 32 for char in name) or name.startswith("$"):
            return "identifier"
        if not node.quoted and not _UNQUOTED.fullmatch(name):
            return "unquoted identifier"
    return None


def _normalize(root: exp.Expression) -> None:
    """Niladic functions become bare words; every identifier becomes its quoted HANA name."""
    for column in list(root.find_all(exp.Column)):
        name = column.this
        if (
            isinstance(name, exp.Identifier)
            and not name.quoted
            and not column.table
            and name.this.upper() in _NILADIC
        ):
            column.replace(exp.Var(this=name.this.upper()))
    for identifier in root.find_all(exp.Identifier):
        if not identifier.quoted:
            identifier.set("this", identifier.this.upper())
            identifier.set("quoted", True)


def _system_name(table: TableName) -> bool:
    """A ``SYS``/``_SYS_*`` object, a monitoring view, or a reference through ``PUBLIC``."""
    if table.db is None:
        return table.name.startswith(("M_", "_SYS"))
    return table.db in ("SYS", "PUBLIC") or table.db.startswith("_SYS")


def _visible_ctes(table: exp.Table, names: list[str]) -> set[str]:
    """CTE names a table reference can mean: all of them, or only the earlier ones in a CTE."""
    node: Any = table
    while node is not None:
        if isinstance(node, exp.CTE):
            return set(names[: cast(exp.With, node.parent).expressions.index(node)])
        node = node.parent
    return set(names)


def _inside(node: exp.Expression, ancestor: exp.Expression) -> bool:
    current: Any = node
    while current is not None:
        if current is ancestor:
            return True
        current = current.parent
    return False


def _cte_names(root: exp.Expression, compiled: Compiled) -> list[str]:
    with_ = root.args.get("with_")
    if not isinstance(with_, exp.With):
        return []
    return [norm(cte.args["alias"].this, compiled.dialect) for cte in with_.expressions]


def _repeated_sources(select: exp.Select, compiled: Compiled) -> list[str]:
    """Names used twice in one FROM."""
    from_ = select.args.get("from_")
    items = [from_.this] if from_ else []
    items += [join.this for join in select.args.get("joins") or []]
    names = []
    for item in items:
        alias = item.args.get("alias")
        if alias is not None:
            names.append(norm(alias.this, compiled.dialect))
        elif isinstance(item, exp.Table):
            names.append(norm(item.this, compiled.dialect))
    return [f"alias {name}" for name in names if names.count(name) > 1]


def unchecked_tables(
    root: exp.Expression, checked: list[exp.Table], compiled: Compiled
) -> list[Violation]:
    """Defense in depth: refuse any table the table rule did not collect.

    A table it did not collect would get neither its row filter nor its masks.
    """
    ctes = _cte_names(root, compiled)
    seen = {id(table) for table in checked}
    refused = []
    for table in root.find_all(exp.Table):
        name = table_name(table, compiled.dialect)
        if name.db is None and (name.name in ctes or name.name == "DUMMY"):
            continue
        if id(table) not in seen:
            refused.append(str(name))
    return [
        violation(ViolationCode.TABLE_NOT_ALLOWED, detail, compiled.language)
        for detail in dict.fromkeys(refused)
    ]


def _sources(root: exp.Expression, compiled: Compiled) -> list[str]:
    """Row sources HANA could resolve differently from the rules, or must never read."""
    dialect = compiled.dialect
    ctes = _cte_names(root, compiled)
    listed = {
        entry.name
        for entry in (
            *(compiled.tables or ()),
            *compiled.filters,
            *compiled.hidden,
            *compiled.masked,
        )
    }
    tables = [(t, table_name(t, dialect)) for t in root.find_all(exp.Table)]
    refused = [f"WITH {name}" for name in ctes if name in listed or ctes.count(name) > 1]
    for select in root.find_all(exp.Select):
        refused += _repeated_sources(select, compiled)

    for table, name in tables:
        if _system_name(name):
            refused.append(str(name))
        elif name.name in ctes:
            if name.db is not None or name.name not in _visible_ctes(table, ctes):
                refused.append(f"{name} (also a WITH name)")
        elif compiled.tables is None and name.db is None and name.name != "DUMMY":
            # Without an allowlist a bare name could be a public synonym of a system view.
            refused.append(f"{name} (needs its schema when the policy lists no tables)")
        alias = table.args.get("alias")
        if alias is not None:
            other = norm(alias.this, dialect)
            if other != name.name and other in listed:
                refused.append(f"alias {other}")
    refused += _ambiguous_names(root, tables, compiled)
    return refused


def _ambiguous_names(
    root: exp.Expression, tables: list[tuple[exp.Table, TableName]], compiled: Compiled
) -> list[str]:
    """Names that stand for two different sources somewhere in the query.

    A derived table may carry the name of a table it reads inside itself.
    """
    used: dict[str, list[tuple[exp.Expression, str]]] = {}
    for table, name in tables:
        alias = table.args.get("alias")
        key = norm(alias.this, compiled.dialect) if alias is not None else name.name
        used.setdefault(key, []).append((table, str(name)))
    for index, subquery in enumerate(root.find_all(exp.Subquery, exp.Lateral)):
        alias = subquery.args.get("alias")
        if alias is not None:
            key = norm(alias.this, compiled.dialect)
            used.setdefault(key, []).append(
                (cast(exp.Expression, subquery), f"derived table {index}")
            )

    refused = []
    for key, found in used.items():
        derived = [node for node, what in found if what.startswith("derived ")]
        meanings = {
            what
            for node, what in found
            if not any(node is not outer and _inside(node, outer) for outer in derived)
        }
        if len(meanings) > 1:
            refused.append(f"alias {key}")
    return refused


def check_hana(sql: str, root: exp.Expression, compiled: Compiled) -> list[Violation]:
    """Refuse what is outside the supported subset; rewrite identifiers of what is inside."""
    lang = compiled.language

    def refuse(code: ViolationCode, details: list[str]) -> list[Violation]:
        return [violation(code, detail, lang) for detail in dict.fromkeys(details)]

    nodes = cast("list[exp.Expression]", list(root.walk()))
    functions: list[str] = []
    sources: list[str] = []
    for node in nodes:
        if isinstance(node, exp.Table) and not isinstance(node.this, exp.Identifier):
            sources.append(node.sql(dialect=compiled.dialect_name)[:80])
        elif isinstance(node, exp.Anonymous):
            # A quoted or qualified name is a user's function, whatever it looks like.
            called = (
                max(function_names(node, compiled.dialect_name), key=len)
                if isinstance(node.this, str)
                else node.sql(dialect=compiled.dialect_name)[:80]
            )
            known = compiled.allowed if compiled.allowed is not None else SAFE_FUNCTIONS
            if not isinstance(node.this, str) or called not in known:
                functions.append(called)
        elif isinstance(node, exp.Column) and node.name.upper() in ("CURRVAL", "NEXTVAL"):
            functions.append(node.name.lower())  # a sequence: NEXTVAL changes it
    if sources:
        return refuse(ViolationCode.TABLE_NOT_ALLOWED, sources)
    if functions:
        return refuse(ViolationCode.DENIED_FUNCTION, functions)

    for node in nodes:
        # `schema.function(..)` allowed by name in allowlist mode is the only dotted call.
        if isinstance(node, exp.Dot) and isinstance(node.expression, exp.Anonymous):
            continue
        problem = _problem(node)
        if problem:
            return refuse(ViolationCode.PARSE_ERROR, [f"unsupported SAP HANA syntax: {problem}"])
    difference = _round_trip(sql, root, compiled)
    if difference is not None:
        return refuse(
            ViolationCode.PARSE_ERROR, [f"unsupported SAP HANA syntax near {difference!r}"]
        )

    _normalize(root)
    return refuse(ViolationCode.TABLE_NOT_ALLOWED, _sources(root, compiled))
