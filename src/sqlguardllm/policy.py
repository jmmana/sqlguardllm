"""The policy: what a query may read, for whom, and how much."""

from __future__ import annotations

import json
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field, fields
from pathlib import Path
from types import MappingProxyType
from typing import Any, Literal

from sqlguardllm.auth import validate_context_from_claims
from sqlguardllm.result import PolicyError

FunctionPolicy = Literal["denylist", "allowlist"]
MaskStrategy = Literal["null", "redact", "hash", "partial", "redact_spans"]
TaintAction = Literal["deny", "approve"]
# SQLAlchemy dialect name -> sqlglot dialect name, where they differ.
_DIALECTS = {"mssql": "tsql", "postgresql": "postgres"}
MASK_STRATEGIES: tuple[str, ...] = ("null", "redact", "hash", "partial", "redact_spans")


def _frozen(value: Collection[str] | None, name: str) -> frozenset[str] | None:
    if value is None:
        return None
    if isinstance(value, str):
        raise PolicyError(f"{name} must be a collection of strings, not a single string")
    items = frozenset(value)
    if not all(isinstance(item, str) and item.strip() for item in items):
        raise PolicyError(f"{name} must contain non-empty strings")
    return items


@dataclass(frozen=True)
class TableWrites:
    """The writes one table accepts. Everything is off unless it is set.

    Experimental: not covered by the 1.x stability guarantee (see docs/STABILITY.md);
    it may change in a minor release.

    Args:
        update: Columns an ``UPDATE`` may set. Empty means no ``UPDATE``.
        insert: Whether ``INSERT`` is allowed.
        delete: Whether ``DELETE`` is allowed.
    """

    update: Collection[str] = frozenset()
    insert: bool = False
    delete: bool = False

    def __post_init__(self) -> None:
        raw_update: Any = self.update
        update = frozenset() if raw_update is False else raw_update
        object.__setattr__(self, "update", _frozen(update, "update") or frozenset())
        for name in ("insert", "delete"):
            if not isinstance(getattr(self, name), bool):
                raise PolicyError(f"{name} must be true or false")


@dataclass(frozen=True)
class WritePolicy:
    """Which single-table writes an agent may propose, and how they are approved.

    Experimental: not covered by the 1.x stability guarantee (see docs/STABILITY.md);
    it may change in a minor release.

    Args:
        tables: Table → :class:`TableWrites` (or a mapping with ``update``, ``insert`` and
            ``delete``). Each table must also be in ``Policy.tables`` when that is set.
        max_rows: Most rows one write may change.
        require_where: Reject ``UPDATE`` and ``DELETE`` without a ``WHERE``.
        approval: ``"required"`` (default): a person approves each write. ``"none"`` applies
            writes without asking; it weakens the human check, so it is never the default.
    """

    tables: Mapping[str, TableWrites | Mapping[str, Any]]
    max_rows: int = 50
    require_where: bool = True
    approval: Literal["required", "none"] = "required"

    def __post_init__(self) -> None:
        if not isinstance(self.tables, Mapping) or not self.tables:
            raise PolicyError("writes.tables must map table names to their allowed writes")
        tables: dict[str, TableWrites] = {}
        for name, rules in self.tables.items():
            if not isinstance(name, str) or not name.strip():
                raise PolicyError("writes.tables keys must be non-empty table names")
            if isinstance(rules, Mapping):
                unknown = sorted(set(rules) - {"update", "insert", "delete"})
                if unknown:
                    raise PolicyError(f"unknown keys in writes.tables[{name!r}]: {unknown}")
                table_rules: Any = TableWrites(**dict(rules))
            else:
                table_rules = rules
            if not isinstance(table_rules, TableWrites):
                raise PolicyError(f"writes.tables[{name!r}] must be a mapping or TableWrites")
            tables[name] = table_rules
        object.__setattr__(self, "tables", MappingProxyType(tables))
        if (
            isinstance(self.max_rows, bool)
            or not isinstance(self.max_rows, int)
            or self.max_rows <= 0
        ):
            raise PolicyError("writes.max_rows must be a positive integer")
        if not isinstance(self.require_where, bool):
            raise PolicyError("writes.require_where must be true or false")
        if self.approval not in ("required", "none"):
            raise PolicyError('writes.approval must be "required" or "none"')


@dataclass(frozen=True)
class Policy:
    """What SQL written by an untrusted source may do.

    Args:
        dialect: Any dialect name sqlglot understands (``"postgres"``, ``"tsql"``, ``"oracle"``…).
        tables: Allowlisted tables, optionally qualified (``"sales.customers"``). ``None`` disables
            the table allowlist, which is not recommended.
        hidden_columns: Columns that may never be referenced, as ``"table.column"``.
        row_filters: Table → boolean SQL expression with ``{context.path}`` placeholders.
        max_rows: Maximum rows a query may return. ``None`` disables the limit.
        default_schema: Schema assumed for unqualified table references.
        denied_functions: Replaces the built-in denylist for the dialect when given.
        extra_denied_functions: Added to the denylist.
        function_policy: ``"denylist"`` (default) or ``"allowlist"``.
        allowed_functions: Functions allowed in ``"allowlist"`` mode.
        max_joins: Maximum joins in the whole query, across every scope. ``None`` = no limit.
        max_subquery_depth: Maximum nesting of subqueries, derived tables and CTEs. ``0`` allows
            none. ``None`` = no limit.
        forbid_cartesian: Reject joins with no ``ON``/``USING`` whose tables aren't linked by an
            equality in ``WHERE``, and every explicit ``CROSS JOIN``.
        required_filters: Table → columns. Every read of the table must be filtered on at least
            one of them in its own ``WHERE`` or ``JOIN … ON``, such as a date range on a large
            fact table.
        output_dialect: Generate the rewritten SQL in this dialect instead of ``dialect``.
        masked_columns: ``"table.column"`` → ``null``, ``redact``, ``hash``, ``partial`` or the
            experimental ``redact_spans`` (``redact`` in SQL). The column may be selected but
            comes back masked; using it to filter, join, group or sort is ``hidden_column``.
        aggregate_only: Table → minimum group size ``k``. The table can only be read through
            aggregates, and groups smaller than ``k`` never come back.
        schema: Table → its columns. Lets ``*`` over a table with masked columns be expanded
            with the masks instead of rejected.
        untrusted_columns: Columns whose values may carry instructions (ticket bodies, reviews),
            as ``"table.column"``. In the MCP server, a result that includes one (also through
            ``*``) taints the session.
        sensitive_tables: Tables a tainted session can't read. Tainted sessions are experimental.
            Experimental: not covered by the 1.x stability guarantee (see docs/STABILITY.md);
            it may change in a minor release.
        on_tainted: What happens to a query on a sensitive table in a tainted session. Only
            ``"deny"`` (reject with ``tainted_session``) is supported; ``"approve"`` is reserved
            for human approval and is rejected for now.
        lint_suppress: ``sqlguardllm lint`` warning code → why it doesn't apply to this policy.
            Only the linter reads it: checking SQL ignores it.
        writes: A :class:`WritePolicy` (or its mapping) that enables ``Guard.check_write``.
            Experimental: not covered by the 1.x stability guarantee (see docs/STABILITY.md);
            it may change in a minor release.
            ``None`` (default) keeps every write rejected. ``Guard.check`` never allows writes.
        procedures: Experimental (not covered by the 1.x stability guarantee, see
            docs/STABILITY.md). Stored procedures a call may target,
            ``name`` → ``{"params": {...}}`` where
            each parameter is a type string (``"nvarchar(50)"``, ``"int"``) or
            ``{"bind": "{user.tenant_id}"}`` (set from the context, never by the model). A
            listed procedure is trusted code: row filters don't apply inside it. ``None``
            (default) rejects every ``EXEC``/``CALL``.
        context_from_claims: Experimental (not covered by the 1.x stability guarantee, see
            docs/STABILITY.md). Only read by ``sqlguardllm mcp --auth oidc``: context path ->
            claim of the verified access token (``{"user.tenant_id": "org_id"}``). The special
            key ``role`` names the claim that selects the role of a policy set. A claim the
            token lacks leaves the value out, so a filter that needs it is rejected with
            ``missing_context``.
        literal_check: Experimental (not covered by the 1.x stability guarantee, see
            docs/STABILITY.md). Opt-in: refuse a query with a string or number literal that looks
            like sensitive data. Keys: ``classes`` (any of ``national_id``, ``card_number``,
            ``email``, ``phone``, ``bank_account``, ``credential``), ``values`` (values the
            application declares sensitive) and ``context_keys`` (dotted keys of the trusted
            context whose values are sensitive). Refused with ``sensitive_literal``; the literal
            is never echoed. ``None`` (default) checks nothing.
        advice: Experimental (not covered by the 1.x stability guarantee, see
            docs/STABILITY.md). Opt-in query advice: findings and a 1-100 score for allowed but
            wasteful queries (``select-star``, ``no-filter``...). ``{"small_tables": [...],
            "weights": {...}, "warn_below": 60, "min_score": None}``. Advice never changes
            the decision unless ``min_score`` is set. ``None`` (default) turns it off.
        data_classes: Experimental (not covered by the 1.x stability guarantee, see
            docs/STABILITY.md). Kinds of sensitive data and what happens to them:
            ``{"email": {"action": "mask", "strategy": "partial"}, "national_id": {"action":
            "hide"}}``. They compile into ``hidden_columns`` and ``masked_columns``; an explicit
            entry in either wins over its class.
        column_classes: ``"table.column"`` -> class name from ``data_classes``.
        not_sensitive: ``"table.column"`` -> why a column that looks sensitive is not (the
            linter skips it). A column can't be here and in ``column_classes``.
    """

    dialect: str
    tables: Collection[str] | None = None
    hidden_columns: Collection[str] = frozenset()
    row_filters: Mapping[str, str] = field(default_factory=dict)
    max_rows: int | None = 1000
    default_schema: str | None = None
    denied_functions: Collection[str] | None = None
    extra_denied_functions: Collection[str] = frozenset()
    function_policy: FunctionPolicy = "denylist"
    allowed_functions: Collection[str] | None = None
    max_joins: int | None = None
    max_subquery_depth: int | None = None
    forbid_cartesian: bool = False
    required_filters: Mapping[str, Collection[str]] = field(default_factory=dict)
    output_dialect: str | None = None
    masked_columns: Mapping[str, str] = field(default_factory=dict)
    aggregate_only: Mapping[str, int] = field(default_factory=dict)
    schema: Mapping[str, Collection[str]] | None = None
    lint_suppress: Mapping[str, str] = field(default_factory=dict)
    untrusted_columns: Collection[str] = frozenset()
    sensitive_tables: Collection[str] = frozenset()
    on_tainted: TaintAction = "deny"
    writes: WritePolicy | Mapping[str, Any] | None = None
    procedures: Mapping[str, Mapping[str, Any]] | None = None
    context_from_claims: Mapping[str, str] = field(default_factory=dict)
    advice: Mapping[str, Any] | None = None
    data_classes: Mapping[str, Any] | None = None
    column_classes: Mapping[str, str] | None = None
    not_sensitive: Mapping[str, str] | None = None
    literal_check: Mapping[str, Any] | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.dialect, str) or not self.dialect.strip():
            raise PolicyError("dialect must be a non-empty string")
        object.__setattr__(self, "tables", _frozen(self.tables, "tables"))
        object.__setattr__(self, "hidden_columns", _frozen(self.hidden_columns, "hidden_columns"))
        object.__setattr__(
            self, "denied_functions", _frozen(self.denied_functions, "denied_functions")
        )
        object.__setattr__(
            self,
            "extra_denied_functions",
            _frozen(self.extra_denied_functions, "extra_denied_functions"),
        )
        object.__setattr__(
            self, "allowed_functions", _frozen(self.allowed_functions, "allowed_functions")
        )
        if not isinstance(self.row_filters, Mapping) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in self.row_filters.items()
        ):
            raise PolicyError("row_filters must map table names to SQL condition strings")
        object.__setattr__(self, "row_filters", MappingProxyType(dict(self.row_filters)))
        if self.max_rows is not None and (
            isinstance(self.max_rows, bool)
            or not isinstance(self.max_rows, int)
            or self.max_rows <= 0
        ):
            raise PolicyError("max_rows must be a positive integer or None")
        if self.function_policy not in ("denylist", "allowlist"):
            raise PolicyError('function_policy must be "denylist" or "allowlist"')
        if self.function_policy == "allowlist" and self.allowed_functions is None:
            raise PolicyError('function_policy="allowlist" requires allowed_functions')
        for name in ("max_joins", "max_subquery_depth"):
            value = getattr(self, name)
            if value is not None and (
                isinstance(value, bool) or not isinstance(value, int) or value < 0
            ):
                raise PolicyError(f"{name} must be a non-negative integer or None")
        if not isinstance(self.forbid_cartesian, bool):
            raise PolicyError("forbid_cartesian must be true or false")
        if not isinstance(self.required_filters, Mapping):
            raise PolicyError("required_filters must map table names to lists of columns")
        required: dict[str, frozenset[str]] = {}
        for table, columns in self.required_filters.items():
            if not isinstance(table, str) or not table.strip():
                raise PolicyError("required_filters keys must be non-empty table names")
            frozen = _frozen(columns, f"required_filters[{table!r}]")
            if not frozen:
                raise PolicyError(f"required_filters[{table!r}] needs at least one column")
            required[table] = frozen
        object.__setattr__(self, "required_filters", MappingProxyType(required))
        if self.output_dialect is not None and (
            not isinstance(self.output_dialect, str) or not self.output_dialect.strip()
        ):
            raise PolicyError("output_dialect must be a non-empty string or None")
        if not isinstance(self.masked_columns, Mapping) or not all(
            isinstance(k, str) and v in MASK_STRATEGIES for k, v in self.masked_columns.items()
        ):
            raise PolicyError(
                f"masked_columns must map table.column to one of {', '.join(MASK_STRATEGIES)}"
            )
        object.__setattr__(self, "masked_columns", MappingProxyType(dict(self.masked_columns)))
        overlap = sorted(set(self.masked_columns) & set(self.hidden_columns))
        if overlap:
            raise PolicyError(f"a column can't be both hidden and masked: {', '.join(overlap)}")
        if not isinstance(self.aggregate_only, Mapping) or not all(
            isinstance(k, str) and isinstance(v, int) and not isinstance(v, bool) and v >= 2
            for k, v in self.aggregate_only.items()
        ):
            raise PolicyError("aggregate_only must map table names to a minimum group size >= 2")
        object.__setattr__(self, "aggregate_only", MappingProxyType(dict(self.aggregate_only)))
        if self.schema is not None:
            if not isinstance(self.schema, Mapping):
                raise PolicyError("schema must map table names to lists of columns")
            frozen_schema: dict[str, tuple[str, ...]] = {}
            for table, columns in self.schema.items():
                if not isinstance(table, str) or not table.strip():
                    raise PolicyError("schema keys must be non-empty table names")
                if isinstance(columns, str) or not columns:
                    raise PolicyError(f"schema[{table!r}] must be a non-empty list of columns")
                items = tuple(columns)
                if not all(isinstance(c, str) and c.strip() for c in items):
                    raise PolicyError(f"schema[{table!r}] must contain non-empty strings")
                frozen_schema[table] = items
            object.__setattr__(self, "schema", MappingProxyType(frozen_schema))
        for name in ("untrusted_columns", "sensitive_tables"):
            object.__setattr__(self, name, _frozen(getattr(self, name), name))
        if self.on_tainted == "approve":
            raise PolicyError('on_tainted: "approve" is not supported yet; use "deny"')
        if self.on_tainted != "deny":
            raise PolicyError('on_tainted must be "deny"')
        if isinstance(self.writes, Mapping):
            unknown = sorted(set(self.writes) - {f.name for f in fields(WritePolicy)})
            if unknown:
                raise PolicyError(f"unknown writes keys: {', '.join(unknown)}")
            object.__setattr__(self, "writes", WritePolicy(**dict(self.writes)))
        if self.writes is not None and not isinstance(self.writes, WritePolicy):
            raise PolicyError("writes must be a WritePolicy, a mapping or None")
        self._check_procedures()
        object.__setattr__(
            self,
            "context_from_claims",
            MappingProxyType(validate_context_from_claims(self.context_from_claims)),
        )
        self._check_lint_suppress()
        self._check_advice()
        self._check_classes()
        if self.literal_check is not None:
            from sqlguardllm.rules.literals import parse_literal_check  # noqa: PLC0415

            parse_literal_check(self.literal_check)  # raises PolicyError on a bad section
            object.__setattr__(self, "literal_check", MappingProxyType(dict(self.literal_check)))

    def _check_classes(self) -> None:
        from sqlguardllm.classes import validate  # noqa: PLC0415 - classes imports this module

        if self.data_classes is None and self.column_classes is None and self.not_sensitive is None:
            return
        classes, columns, reasons = validate(self)
        object.__setattr__(self, "data_classes", classes)
        object.__setattr__(self, "column_classes", columns)
        object.__setattr__(self, "not_sensitive", reasons)

    def _check_advice(self) -> None:
        from sqlguardllm.advice import parse_config  # noqa: PLC0415 - advice imports the rules

        parse_config(self.advice)  # raises PolicyError on a bad section
        if self.advice is not None:
            object.__setattr__(self, "advice", MappingProxyType(dict(self.advice)))

    def _check_procedures(self) -> None:
        if self.procedures is None:
            return
        if not isinstance(self.procedures, Mapping) or not self.procedures:
            raise PolicyError("procedures must map procedure names to their definition")
        frozen: dict[str, Mapping[str, Any]] = {}
        for name, spec in self.procedures.items():
            if not isinstance(name, str) or not name.strip():
                raise PolicyError("procedures keys must be non-empty procedure names")
            if not isinstance(spec, Mapping):
                raise PolicyError(f"procedures[{name!r}] must be a mapping with params")
            unknown = sorted(set(spec) - {"params"})
            if unknown:
                raise PolicyError(f"unknown keys in procedures[{name!r}]: {unknown}")
            params = spec.get("params", {})
            if not isinstance(params, Mapping):
                raise PolicyError(f"procedures[{name!r}].params must be a mapping")
            clean: dict[str, Any] = {}
            for pname, ptype in params.items():
                if not isinstance(pname, str) or not pname.strip():
                    raise PolicyError(f"procedures[{name!r}] has an empty parameter name")
                if isinstance(ptype, str):
                    if not ptype.strip():
                        raise PolicyError(f"procedures[{name!r}].params[{pname!r}] needs a type")
                    clean[pname] = ptype
                elif isinstance(ptype, Mapping):
                    if set(ptype) != {"bind"} or not isinstance(ptype["bind"], str):
                        raise PolicyError(
                            f"procedures[{name!r}].params[{pname!r}] must be a type string "
                            'or {"bind": "{context.path}"}'
                        )
                    clean[pname] = {"bind": ptype["bind"]}
                else:
                    raise PolicyError(
                        f"procedures[{name!r}].params[{pname!r}] must be a type string or a bind"
                    )
            frozen[name] = MappingProxyType({"params": MappingProxyType(clean)})
        object.__setattr__(self, "procedures", MappingProxyType(frozen))

    def _check_lint_suppress(self) -> None:
        from sqlguardllm.lint import LINT_CODES  # noqa: PLC0415 - lint imports this module

        if not isinstance(self.lint_suppress, Mapping):
            raise PolicyError(
                "lint_suppress must map lint codes to the reason for suppressing them"
            )
        for code, reason in self.lint_suppress.items():
            if code not in LINT_CODES:
                raise PolicyError(f"unknown lint code in lint_suppress: {code!r}")
            if not isinstance(reason, str) or not reason.strip():
                raise PolicyError(f"lint_suppress[{code!r}] needs the reason as a non-empty string")
        object.__setattr__(self, "lint_suppress", MappingProxyType(dict(self.lint_suppress)))

    @classmethod
    def from_database(
        cls,
        url: str,
        *,
        include: Collection[str] | None = None,
        exclude: Collection[str] | None = None,
        schemas: Collection[str] | None = None,
        **options: Any,
    ) -> Policy:
        """Build a policy whose ``tables`` and ``schema`` are read from a live database.

        Experimental: not covered by the 1.x stability guarantee (see docs/STABILITY.md);
        it may change in a minor release.

        Needs ``pip install "sqlguardllm[db]"`` and your database driver. Only names are read.
        ``include``/``exclude`` are glob patterns over table names (``"invoice*"``,
        ``"audit_*"``); ``schemas`` limits which schemas are read. ``dialect`` is taken from the
        URL unless you pass it. Every other option (``hidden_columns``, ``row_filters``…) is
        passed through. Check the result: reading a database is a starting point, not a review.

        >>> Policy.from_database("postgresql+psycopg://reader@host/db", exclude=["audit_*"])
        """
        from sqlguardllm.introspect import read_database  # noqa: PLC0415

        found, dialect = read_database(url, include=include, exclude=exclude, schemas=schemas)
        if not found:
            raise PolicyError("no table matched: check the schemas and the include/exclude filters")
        values: dict[str, Any] = {"dialect": _DIALECTS.get(dialect, dialect)}
        values.update(options)
        values["tables"] = sorted(found)
        values["schema"] = found
        return cls(**values)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Policy:
        """Build a policy from a mapping, rejecting unknown keys."""
        known = {f.name for f in fields(cls)}
        unknown = sorted(set(data) - known)
        if unknown:
            raise PolicyError(f"unknown policy keys: {', '.join(unknown)}")
        if "dialect" not in data:
            raise PolicyError("the policy needs a dialect")
        return cls(**dict(data))

    @classmethod
    def from_file(cls, path: str | Path) -> Policy:
        """Load a policy from a ``.json``, ``.yaml`` or ``.yml`` file.

        YAML needs the optional extra: ``pip install "sqlguardllm[yaml]"``.
        """
        return cls.from_dict(read_mapping(path))


def read_mapping(path: str | Path) -> Mapping[str, Any]:
    """Read a ``.json``, ``.yaml`` or ``.yml`` file whose top level is a mapping."""
    file = Path(path)
    text = file.read_text(encoding="utf-8")
    if file.suffix.lower() in (".yaml", ".yml"):
        try:
            import yaml  # noqa: PLC0415
        except ImportError as exc:  # pragma: no cover - depends on the environment
            raise PolicyError('YAML policies need: pip install "sqlguardllm[yaml]"') from exc
        try:
            data = yaml.safe_load(text)
        except yaml.YAMLError as exc:
            raise PolicyError("invalid YAML syntax") from exc
    else:
        data = json.loads(text)
    if not isinstance(data, Mapping):
        raise PolicyError(f"{file} must contain a mapping at the top level")
    return data
