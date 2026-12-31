"""Query advice: findings and a 1-100 score for queries that are allowed but wasteful (#291).

Experimental: not covered by the 1.x stability guarantee (see docs/STABILITY.md); it may
change in a minor release.

A deterministic pass over the same syntax tree the guard checks, run on the model's SQL
**before** the rewrite, so nothing it reports can contain a context value. It never runs a
query and never asks a database. Advice does not change the decision unless the policy sets
``min_score``. Off unless the policy has an ``advice`` section.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from sqlglot import exp
from sqlglot.optimizer.scope import Scope

from sqlguardllm._compiled import Compiled
from sqlguardllm.result import PolicyError
from sqlguardllm.rules.complexity import _depth, _unlinked_sources
from sqlguardllm.rules.limit import current_limit
from sqlguardllm.rules.sources import scope_sources

#: Stable finding codes, with the default penalty of each.
DEFAULT_WEIGHTS: Mapping[str, int] = MappingProxyType(
    {
        "select-star": 15,
        "no-filter": 25,
        "no-row-bound": 10,
        "leading-wildcard": 10,
        "function-on-filtered-column": 10,
        "or-chain": 8,
        "unlinked-join": 25,
        "deep-nesting": 8,
        "order-without-limit": 5,
    }
)
FINDING_CODES = tuple(DEFAULT_WEIGHTS)
OR_BRANCHES = 3  # more OR branches than this, over different columns, is an or-chain
NESTING = 2  # deeper than this many subqueries, derived tables and CTEs
REPEAT_CAP = 2  # a finding counts at most this many times toward the penalty
_CONFIG_KEYS = frozenset({"enabled", "small_tables", "weights", "warn_below", "min_score"})
_COMPARISONS = (exp.EQ, exp.NEQ, exp.GT, exp.GTE, exp.LT, exp.LTE, exp.Like, exp.ILike, exp.In)
_CLAUSES = ("projected", "filtered", "joined", "grouped", "ordered", "in_functions")


@dataclass(frozen=True)
class AdviceConfig:
    """The validated ``advice`` section of a policy."""

    small_tables: frozenset[str] = frozenset()
    weights: Mapping[str, int] = field(default_factory=lambda: DEFAULT_WEIGHTS)
    warn_below: int | None = None
    min_score: int | None = None


def _score_limit(config: Mapping[str, Any], key: str) -> int | None:
    value = config.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 100:
        raise PolicyError(f"advice.{key} must be an integer from 1 to 100 or None")
    return value


def parse_config(raw: Mapping[str, Any] | None) -> AdviceConfig | None:
    """Validate the policy's ``advice`` section. ``None`` (or ``enabled: false``) turns it off."""
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise PolicyError("advice must be a mapping")
    unknown = sorted(set(raw) - _CONFIG_KEYS)
    if unknown:
        raise PolicyError(f"unknown advice keys: {', '.join(unknown)}")
    enabled = raw.get("enabled", True)
    if not isinstance(enabled, bool):
        raise PolicyError("advice.enabled must be true or false")
    tables = raw.get("small_tables", ())
    if isinstance(tables, str) or not isinstance(tables, Collection):
        raise PolicyError("advice.small_tables must be a list of table names")
    if not all(isinstance(t, str) and t.strip() for t in tables):
        raise PolicyError("advice.small_tables must be a list of table names")
    weights = dict(DEFAULT_WEIGHTS)
    given = raw.get("weights", {})
    if not isinstance(given, Mapping):
        raise PolicyError("advice.weights must map finding codes to penalties")
    for code, penalty in given.items():
        if code not in DEFAULT_WEIGHTS:
            raise PolicyError(f"unknown finding code in advice.weights: {code!r}")
        if isinstance(penalty, bool) or not isinstance(penalty, int) or not 0 <= penalty <= 100:
            raise PolicyError(f"advice.weights[{code!r}] must be an integer from 0 to 100")
        weights[code] = penalty
    config = AdviceConfig(
        small_tables=frozenset(t.strip().lower() for t in tables),
        weights=MappingProxyType(weights),
        warn_below=_score_limit(raw, "warn_below"),
        min_score=_score_limit(raw, "min_score"),
    )
    return config if enabled else None


@dataclass(frozen=True)
class Finding:
    """One thing that makes a query wasteful. The code is stable; the detail names the SQL."""

    code: str
    detail: str
    penalty: int


@dataclass(frozen=True)
class Advice:
    """Findings, the score they add up to and which columns are used how.

    Attributes:
        score: 100 for a clean, bounded query; lower is worse. Never below 1.
        findings: What lowered the score, most expensive first.
        columns: Clause → column names as written in the query (``"o.total"`` or ``"total"``):
            ``projected``, ``filtered`` (``WHERE``/``HAVING``), ``joined``, ``grouped``,
            ``ordered`` and ``in_functions`` (wrapped in a function or cast).
        tables: Table → clause → column names, with aliases and subqueries resolved to the
            physical table (``{"orders": {"projected": ("id",), "filtered": ("total",)}}``),
            using the same resolution as ``Guard.explain()``. A column that can't be tied to one
            table is left out; a column of a derived table or CTE is counted where it is read.
        warn: True when ``score`` is below the policy's ``warn_below``.
    """

    score: int
    findings: tuple[Finding, ...] = ()
    columns: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    warn: bool = False
    tables: Mapping[str, Mapping[str, tuple[str, ...]]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "score": self.score,
            "warn": self.warn,
            "findings": [
                {"code": f.code, "detail": f.detail, "penalty": f.penalty} for f in self.findings
            ],
            "columns": {clause: list(names) for clause, names in self.columns.items()},
            "tables": {
                table: {clause: list(names) for clause, names in clauses.items()}
                for table, clauses in self.tables.items()
            },
        }


def _is_function(node: object) -> bool:
    """A real function or cast. sqlglot makes ``AND`` and ``OR`` functions too, and aggregates
    are not what makes a filter slow."""
    return isinstance(node, exp.Func) and not isinstance(node, (exp.Connector, exp.AggFunc))


def _outer_selects(node: exp.Expr) -> list[exp.Select]:
    node = node.unnest() if isinstance(node, exp.Paren) else node
    if isinstance(node, exp.Select):
        return [node]
    if isinstance(node, exp.SetOperation):
        return [*_outer_selects(node.left), *_outer_selects(node.right)]
    return []


def _label(column: exp.Column) -> str:
    return f"{column.table}.{column.name}" if column.table else column.name


def _is_single_row(select: exp.Select) -> bool:
    """An aggregate with no GROUP BY returns one row: it needs no row bound."""
    return not select.args.get("group") and any(
        isinstance(e.unalias(), exp.AggFunc) for e in select.expressions
    )


def _select_star(root: exp.Expr) -> list[str]:
    found: list[str] = []
    for select in _outer_selects(root):
        for item in select.expressions:
            target = item.unalias()
            if isinstance(target, exp.Star):
                found.append("*")
            elif isinstance(target, exp.Column) and isinstance(target.this, exp.Star):
                found.append(f"{target.table}.*" if target.table else "*")
    return found


def _unfiltered(scopes: list[Scope], small: frozenset[str]) -> list[str]:
    found: list[str] = []
    for scope in scopes:
        select = scope.expression
        if not isinstance(select, exp.Select) or select.args.get("where"):
            continue
        for source in scope.sources.values():
            if not isinstance(source, exp.Table):
                continue
            name = ".".join(p.name for p in source.parts).lower()
            if name in small or source.name.lower() in small:
                continue
            found.append(source.name)
    return found


def _leading_wildcards(root: exp.Expr) -> list[str]:
    found: list[str] = []
    for like in root.find_all(exp.Like, exp.ILike):
        pattern = like.expression
        if isinstance(pattern, exp.Literal) and pattern.is_string and pattern.name[:1] == "%":
            column = like.this.find(exp.Column)
            found.append(column.name if column else pattern.name)
    return found


def _functions_on_columns(root: exp.Expr) -> list[str]:
    found: list[str] = []
    conditions = [w.this for w in root.find_all(exp.Where)]
    conditions += [j.args["on"] for j in root.find_all(exp.Join) if j.args.get("on")]
    for condition in conditions:
        for comparison in condition.find_all(*_COMPARISONS):
            for side in (comparison.this, comparison.args.get("expression")):
                if _is_function(side):
                    column = side.find(exp.Column)
                    if column is not None:
                        found.append(column.name)
    return found


def _or_chains(root: exp.Expr) -> list[str]:
    found: list[str] = []
    for where in root.find_all(exp.Where):
        node = where.this
        leaves: list[exp.Expr] = []
        stack = [node]
        while stack:
            current = stack.pop()
            current = current.unnest() if isinstance(current, exp.Paren) else current
            if isinstance(current, exp.Or):
                stack += [current.left, current.right]
            else:
                leaves.append(current)
        if len(leaves) <= OR_BRANCHES:
            continue
        names = {c.name.lower() for leaf in leaves for c in leaf.find_all(exp.Column)}
        if len(names) > 1:
            found.append(f"{len(leaves)} branches over {', '.join(sorted(names))}")
    return found


def _column_use(root: exp.Expr) -> dict[str, tuple[str, ...]]:
    use: dict[str, set[str]] = {clause: set() for clause in _CLAUSES}
    for column in root.find_all(exp.Column):
        if isinstance(column.this, exp.Star):
            continue
        label = _label(column)
        node: exp.Expr | None = column
        in_function = False
        while node is not None:
            parent = node.parent
            if _is_function(parent):
                in_function = True
            if isinstance(parent, exp.Join):
                use["joined"].add(label)
                break
            if isinstance(parent, (exp.Where, exp.Having)):
                use["filtered"].add(label)
                break
            if isinstance(parent, exp.Group):
                use["grouped"].add(label)
                break
            if isinstance(parent, exp.Order):
                use["ordered"].add(label)
                break
            if isinstance(parent, exp.Select) and node in parent.expressions:
                use["projected"].add(label)
                break
            node = parent
        if in_function:
            use["in_functions"].add(label)
    return {clause: tuple(sorted(names)) for clause, names in use.items() if names}


_CLAUSE_OF = {
    "expressions": "projected",
    "where": "filtered",
    "having": "filtered",
    "qualify": "filtered",
    "joins": "joined",
    "group": "grouped",
    "order": "ordered",
}


def _tables_use(
    scopes: list[Scope], refs: Sequence[Any], compiled: Compiled
) -> dict[str, dict[str, tuple[str, ...]]]:
    """Per physical table, which columns are used in which clause (the resolution of explain)."""
    from sqlguardllm._names import norm  # noqa: PLC0415 - explain imports this module
    from sqlguardllm.explain import (  # noqa: PLC0415
        _clause,
        _nearest_sources,
        _schema_owner,
    )
    from sqlguardllm.rules.columns import _visible_sources, scope_columns  # noqa: PLC0415

    dialect = compiled.dialect
    physical = {id(ref.table): str(ref.name) for ref in refs}
    use: dict[str, dict[str, set[str]]] = {}

    def put(source: object, clause: str, name: str, wrapped: bool = False) -> None:
        table = physical.get(id(source)) if isinstance(source, exp.Table) else None
        if table is None:
            return
        slots = use.setdefault(table, {})
        slots.setdefault(clause, set()).add(name)
        if wrapped:
            slots.setdefault("in_functions", set()).add(name)

    for scope in scopes:
        select = scope.expression
        if not isinstance(select, exp.Select):
            continue
        visible = {norm(a, dialect): s for a, s in _visible_sources(scope).items()}
        for projection in select.expressions:
            if isinstance(projection, exp.Star):
                for source in scope_sources(scope):
                    put(source, "projected", "*")
            elif (
                isinstance(projection, exp.Column)
                and isinstance(projection.this, exp.Star)
                and projection.table
            ):
                put(visible.get(norm(projection.args["table"], dialect)), "projected", "*")
        aliases = {norm(i.alias, dialect) for i in select.expressions if isinstance(i, exp.Alias)}
        for column in scope_columns(scope):
            if not isinstance(column.this, exp.Identifier):
                continue
            if column.find_ancestor(exp.Select) is not select:
                continue
            name = norm(column.this, dialect)
            clause = _CLAUSE_OF.get(_clause(column, select) or "")
            if clause is None:
                continue
            wrapped = any(_is_function(a) for a in _ancestors_until(column, select))
            if column.table:
                put(visible.get(norm(column.args["table"], dialect)), clause, name, wrapped)
                continue
            if name in aliases and clause != "projected":
                continue  # an output alias in GROUP BY, HAVING or ORDER BY
            sources = _nearest_sources(scope)
            owner = sources[0] if len(sources) == 1 else _schema_owner(name, sources, compiled)
            if owner is not None:
                put(owner, clause, name, wrapped)
    return {
        table: {clause: tuple(sorted(names)) for clause, names in sorted(clauses.items())}
        for table, clauses in sorted(use.items())
    }


def _ancestors_until(node: exp.Expr, stop: exp.Expr) -> list[exp.Expr]:
    found: list[exp.Expr] = []
    current = node.parent
    while current is not None and current is not stop:
        found.append(current)
        current = current.parent
    return found


def analyze(
    root: exp.Expression, scopes: list[Scope], compiled: Compiled, refs: Sequence[Any] = ()
) -> Advice | None:
    """Findings and the score for a parsed query, or ``None`` when advice is off or there is
    nothing to analyze (a procedure call, a statement that did not parse)."""
    config = compiled.advice
    if config is None or not scopes or not _outer_selects(root):
        return None
    raw: list[tuple[str, str]] = []
    raw += [("select-star", d) for d in _select_star(root)]
    raw += [("no-filter", d) for d in _unfiltered(scopes, config.small_tables)]
    outer = _outer_selects(root)
    unbounded = current_limit(root) is None and not any(
        s.args.get("limit") or s.args.get("fetch") for s in outer
    )
    if unbounded and not all(_is_single_row(s) for s in outer):
        raw.append(("no-row-bound", "no LIMIT, TOP or FETCH"))
        if any(s.args.get("order") for s in outer):
            raw.append(("order-without-limit", "ORDER BY with no row bound"))
    raw += [("leading-wildcard", d) for d in _leading_wildcards(root)]
    raw += [("function-on-filtered-column", d) for d in _functions_on_columns(root)]
    raw += [("or-chain", d) for d in _or_chains(root)]
    for scope in scopes:
        if isinstance(scope.expression, exp.Select):
            raw += [("unlinked-join", d) for d in _unlinked_sources(scope.expression, compiled)]
    depth = max((_depth(scope) for scope in scopes), default=0)
    if depth > NESTING:
        raw.append(("deep-nesting", f"depth {depth}"))

    counted: dict[str, int] = {}
    findings: list[Finding] = []
    for code, detail in raw:
        counted[code] = counted.get(code, 0) + 1
        penalty = config.weights[code] if counted[code] <= REPEAT_CAP else 0
        findings.append(Finding(code, detail, penalty))
    findings.sort(key=lambda f: (-f.penalty, f.code, f.detail))
    score = max(1, 100 - sum(f.penalty for f in findings))
    return Advice(
        score=score,
        findings=tuple(findings),
        columns=MappingProxyType(_column_use(root)),
        tables=MappingProxyType(_tables_use(scopes, refs, compiled)),
        warn=config.warn_below is not None and score < config.warn_below,
    )
