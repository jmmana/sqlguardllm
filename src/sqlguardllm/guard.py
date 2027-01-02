"""The Guard: compile a policy once, then check and rewrite SQL."""

from __future__ import annotations

import functools
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, TypeVar, cast

import sqlglot
from sqlglot import exp
from sqlglot.dialects.dialect import Dialect
from sqlglot.errors import SqlglotError
from sqlglot.optimizer.scope import Scope, traverse_scope

from sqlguardllm._compiled import Compiled, CompiledWrites, LiteralCheck, RowFilter, WriteRules
from sqlguardllm._names import TableName, find, norm, parse_column_entry, parse_table_entry
from sqlguardllm.advice import Advice, analyze, parse_config
from sqlguardllm.audit import AuditEvent, AuditLog, as_audit_log, policy_fingerprint
from sqlguardllm.classes import effective_columns
from sqlguardllm.data.denied_functions import default_denylist
from sqlguardllm.dialects import writer  # also registers ours in sqlglot
from sqlguardllm.dialects.postgres import keep_at_names
from sqlguardllm.explain import Explanation, classes_read, protections, read_columns
from sqlguardllm.messages import LANGUAGES, violation
from sqlguardllm.policy import Policy, TableWrites, WritePolicy
from sqlguardllm.result import (
    CheckResult,
    GuardViolation,
    PolicyError,
    Violation,
    ViolationCode,
    WriteCheckResult,
)
from sqlguardllm.rules.aggregate_only import (
    AggregatePlan,
    apply_aggregate_only,
    check_aggregate_only,
)
from sqlguardllm.rules.columns import check_columns
from sqlguardllm.rules.complexity import check_complexity
from sqlguardllm.rules.engine_reads import check_engine_reads
from sqlguardllm.rules.functions import check_functions
from sqlguardllm.rules.hana import check_hana, unchecked_tables
from sqlguardllm.rules.limit import apply_limit, current_limit
from sqlguardllm.rules.literals import check_literals, parse_literal_check
from sqlguardllm.rules.masking import HASH_TEMPLATES, MaskPlan, apply_masks, plan_masks
from sqlguardllm.rules.procedures import (
    check_procedure_statement,
    compile_procedures,
    is_procedure_statement,
)
from sqlguardllm.rules.required_filters import check_required_filters
from sqlguardllm.rules.row_filters import apply_filters, compile_filter, link_parents
from sqlguardllm.rules.sources import PhysicalRef, collect_sources, mark_recursion, read_bare_hints
from sqlguardllm.rules.statement import check_statements
from sqlguardllm.rules.writes import check_write_statement

R = TypeVar("R")


def _first_line(exc: Exception) -> str:
    text = str(exc).strip().splitlines()
    return (text[0] if text else type(exc).__name__)[:200]


def _compile(policy: Policy, language: str) -> Compiled:
    if language not in LANGUAGES:
        raise PolicyError(f"language must be one of {', '.join(LANGUAGES)}")
    dialect_name = policy.dialect.lower()
    try:
        dialect = Dialect.get_or_raise(dialect_name)
    except (ValueError, SqlglotError) as exc:
        raise PolicyError(f"unknown dialect {policy.dialect!r}") from exc
    output_name = (policy.output_dialect or dialect_name).lower()
    try:
        Dialect.get_or_raise(output_name)
    except (ValueError, SqlglotError) as exc:
        raise PolicyError(f"unknown output_dialect {policy.output_dialect!r}") from exc
    if "hana" in (dialect_name, output_name):
        if dialect_name != output_name:
            raise PolicyError("hana can't be combined with a different output_dialect")
        if policy.writes is not None or policy.procedures is not None:
            raise PolicyError("hana is read-only: writes and procedures are not supported")

    tables = (
        tuple(parse_table_entry(t, dialect, dialect_name) for t in sorted(policy.tables))
        if policy.tables is not None
        else None
    )
    default_schema = norm(policy.default_schema, dialect) if policy.default_schema else None
    if (
        dialect_name == "hana"
        and default_schema is not None
        and (default_schema in ("SYS", "PUBLIC") or default_schema.startswith("_SYS"))
    ):
        raise PolicyError(f"hana: {policy.default_schema!r} can't be the default schema")

    hidden_entries, masked_entries = effective_columns(policy)
    hidden: dict[TableName, set[str]] = {}
    for entry in sorted(hidden_entries):
        table, column = parse_column_entry(entry, dialect, dialect_name)
        hidden.setdefault(table, set()).add(column)

    filters: dict[TableName, RowFilter] = {}
    for key, template in sorted(policy.row_filters.items()):
        table = parse_table_entry(key, dialect, dialect_name)
        if tables is not None and find(tables, table, default_schema) is None:
            raise PolicyError(f"row filter for {key!r}, which is not in the allowed tables")
        filters[table] = compile_filter(table, template, dialect_name)
    filters = link_parents(filters, dialect, default_schema)

    required: dict[TableName, frozenset[str]] = {}
    for key, columns in sorted(policy.required_filters.items()):
        table = parse_table_entry(key, dialect, dialect_name)
        if tables is not None and find(tables, table, default_schema) is None:
            raise PolicyError(f"required filter for {key!r}, which is not in the allowed tables")
        required[table] = frozenset(norm(column, dialect) for column in columns)

    masked: dict[TableName, dict[str, str]] = {}
    for entry, strategy in sorted(masked_entries.items()):
        table, column = parse_column_entry(entry, dialect, dialect_name)
        if tables is not None and find(tables, table, default_schema) is None:
            raise PolicyError(f"masked column {entry!r} is on a table outside the allowed tables")
        if table in hidden and column in hidden[table]:
            raise PolicyError(f"a column can't be both hidden and masked: {entry!r}")
        if strategy == "hash" and output_name not in HASH_TEMPLATES:
            raise PolicyError(
                f"the hash mask is not available for {output_name}; use null, redact or partial"
            )
        masked.setdefault(table, {})[column] = strategy

    classified: dict[TableName, dict[str, str]] = {}
    for entry, name in sorted((policy.column_classes or {}).items()):
        table, column = parse_column_entry(entry, dialect, dialect_name)
        classified.setdefault(table, {})[column] = name

    aggregate_only: dict[TableName, int] = {}
    for key, k in sorted(policy.aggregate_only.items()):
        table = parse_table_entry(key, dialect, dialect_name)
        if tables is not None and find(tables, table, default_schema) is None:
            raise PolicyError(f"aggregate_only for {key!r}, which is not in the allowed tables")
        aggregate_only[table] = k

    schema: dict[TableName, tuple[str, ...]] = {}
    for key, columns in sorted((policy.schema or {}).items()):
        schema[parse_table_entry(key, dialect, dialect_name)] = tuple(
            norm(column, dialect) for column in columns
        )

    untrusted: dict[TableName, set[str]] = {}
    for entry in sorted(policy.untrusted_columns):
        table, column = parse_column_entry(entry, dialect, dialect_name)
        if tables is not None and find(tables, table, default_schema) is None:
            raise PolicyError(f"untrusted column {entry!r} is outside the allowed tables")
        untrusted.setdefault(table, set()).add(column)
    sensitive = tuple(
        parse_table_entry(key, dialect, dialect_name) for key in sorted(policy.sensitive_tables)
    )
    for table in sensitive:
        if tables is not None and find(tables, table, default_schema) is None:
            raise PolicyError(f"sensitive table {str(table)!r} is outside the allowed tables")
        if any(entry.name == table.name for entry in untrusted):
            raise PolicyError(
                f"a table can't be both sensitive and hold untrusted columns: {str(table)!r}"
            )

    literal_check: LiteralCheck | None = (
        parse_literal_check(policy.literal_check) if policy.literal_check is not None else None
    )
    compiled_writes: CompiledWrites | None = None
    write_policy = policy.writes
    if isinstance(write_policy, WritePolicy):
        write_tables: dict[TableName, WriteRules] = {}
        for key, rules in sorted(write_policy.tables.items()):
            table = parse_table_entry(key, dialect, dialect_name)
            if tables is not None and find(tables, table, default_schema) is None:
                raise PolicyError(f"writes for {key!r}, which is not in the allowed tables")
            assert isinstance(rules, TableWrites)  # normalized by WritePolicy
            if table in write_tables or find(write_tables.keys(), table, default_schema):
                raise PolicyError(f"writes.tables has more than one entry for {table}: {key!r}")
            updatable = frozenset(norm(column, dialect) for column in rules.update)
            table_filter = find(filters.keys(), table, default_schema)
            if table_filter is not None:
                used = {
                    norm(column.this, dialect)
                    for column in filters[table_filter].condition.find_all(exp.Column)
                    if isinstance(column.this, exp.Identifier)
                }
                clash = sorted(updatable & used)
                if clash:
                    raise PolicyError(
                        f"writes.tables[{key!r}].update lists {', '.join(clash)}, which the "
                        "row filter of the table uses: an UPDATE could move a row out of it"
                    )
            write_tables[table] = WriteRules(
                update=updatable,
                insert=rules.insert,
                delete=rules.delete,
            )
        compiled_writes = CompiledWrites(
            tables=write_tables,
            max_rows=write_policy.max_rows,
            require_where=write_policy.require_where,
            approval=write_policy.approval,
        )

    try:
        compiled_procedures = (
            compile_procedures(policy.procedures, default_schema)
            if policy.procedures is not None
            else None
        )
    except ValueError as exc:
        raise PolicyError(str(exc)) from exc

    base = (
        policy.denied_functions
        if policy.denied_functions is not None
        else default_denylist(dialect_name)
    )
    denied = frozenset(name.lower() for name in (*base, *policy.extra_denied_functions))
    allowed = (
        frozenset(name.lower() for name in policy.allowed_functions)
        if policy.function_policy == "allowlist" and policy.allowed_functions is not None
        else None
    )
    return Compiled(
        dialect=dialect,
        dialect_name=dialect_name,
        language=language,
        tables=tables,
        hidden={table: frozenset(columns) for table, columns in hidden.items()},
        filters=filters,
        denied=denied,
        allowed=allowed,
        max_rows=policy.max_rows,
        default_schema=default_schema,
        output_dialect_name=output_name,
        max_joins=policy.max_joins,
        max_subquery_depth=policy.max_subquery_depth,
        forbid_cartesian=policy.forbid_cartesian,
        advice=parse_config(policy.advice),
        literal_check=literal_check,
        classified=classified,
        required=required,
        masked=masked,
        aggregate_only=aggregate_only,
        schema=schema,
        untrusted={table: frozenset(columns) for table, columns in untrusted.items()},
        sensitive=sensitive,
        writes=compiled_writes,
        procedures=compiled_procedures,
    )


@dataclass
class _State:
    """One pass of the pipeline over a query, shared by ``check()`` and ``explain()``."""

    violations: list[Violation]
    root: exp.Expression | None = None
    scopes: list[Scope] = field(default_factory=list)
    refs: list[PhysicalRef] = field(default_factory=list)
    masks: MaskPlan = field(default_factory=MaskPlan)
    aggregates: AggregatePlan = field(default_factory=AggregatePlan)
    filters: list[tuple[str, str]] = field(default_factory=list)  # (table, bound condition)
    sql: str | None = None
    advice: Advice | None = None


class Guard:
    """Validates and rewrites SQL written by an untrusted source, following a :class:`Policy`.

    Args:
        policy: What queries may read.
        language: Language of violation messages, ``"en"`` (default) or ``"es"``.
        pretty: Pretty-print the rewritten SQL.
        audit: Where to record every decision of :meth:`check`: an :class:`AuditLog` or a
            callable taking the :class:`AuditEvent`. ``None`` (default) records nothing.
        role: Role name to put in audit events (set by :meth:`PolicySet.guard`).

    Raises:
        PolicyError: If the policy is invalid (checked once, here).
    """

    def __init__(
        self,
        policy: Policy,
        *,
        language: str = "en",
        pretty: bool = False,
        audit: AuditLog | Callable[[AuditEvent], None] | None = None,
        role: str | None = None,
    ) -> None:
        self.policy = policy
        self._compiled = _compile(policy, language)
        self._pretty = pretty
        self._audit = as_audit_log(audit)
        self._role = role
        self._fingerprint = policy_fingerprint(policy) if self._audit is not None else ""

    def check(self, sql: str, context: Mapping[str, Any] | None = None) -> CheckResult:
        """Validate ``sql`` and, when it is allowed, return the rewritten SQL to execute.

        Args:
            sql: The SQL written by the model, agent or user.
            context: Values for row-filter placeholders, from the authenticated user, never
                from the model's output. ``{"user": {"branches": [1, 2]}}`` fills
                ``{user.branches}``.
        """
        audit = self._audit
        started = time.perf_counter() if audit is not None else 0.0
        state = self._analyze(sql)
        self._check_literals(state, context)
        self._call_procedure(state, context)
        self._rewrite(state, context)
        result = self._result(state)
        if audit is None:
            return result
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        delivered = audit.record(
            sql=sql,
            dialect=self._compiled.dialect_name,
            policy_fingerprint=self._fingerprint,
            role=self._role,
            allowed=result.ok,
            violation_codes=(v.code.value for v in result.violations),
            tables={str(ref.name) for ref in state.refs},
            duration_ms=elapsed_ms,
            context=context,
        )
        if not delivered and audit.strict and result.ok:
            # Fail closed: a decision that can't be recorded is not an allowance.
            return CheckResult(
                ok=False,
                violations=(violation(ViolationCode.AUDIT_FAILURE, "", self._compiled.language),),
            )
        return result

    def check_write(self, sql: str, context: Mapping[str, Any] | None = None) -> WriteCheckResult:
        """Validate a single-table ``INSERT``, ``UPDATE`` or ``DELETE`` against ``policy.writes``.

        Experimental: not covered by the 1.x stability guarantee (see docs/STABILITY.md);
        it may change in a minor release.

        Static only: nothing runs. Without ``writes`` in the policy every write is rejected
        (``write_not_allowed``). On success ``sql`` has the row filters ANDed into the
        ``WHERE`` (or enforced on the ``INSERT`` values). The row count is only known by
        running the write, so ``too_many_rows`` here covers only the rows an ``INSERT`` lists.
        ``check()`` is unchanged and still rejects every write.

        ``ok`` is not safe to execute without a row-count check: the rows an ``UPDATE`` or
        ``DELETE`` changes are unknown statically, so run it in a transaction and compare the
        affected rows with ``max_rows`` (``row_cap_enforced`` is always ``False``). The decision
        is recorded through the same audit log as :meth:`check` (with ``AuditLog(strict=True)``
        a decision that can't be recorded is ``audit_failure``); the event's tables hold
        ``"<operation>:<table>"``.

        Args:
            sql: The SQL written by the model, agent or user.
            context: Values for row-filter placeholders, as in :meth:`check`.
        """
        if not isinstance(sql, str):
            raise TypeError("sql must be a string")
        audit = self._audit
        started = time.perf_counter() if audit is not None else 0.0
        result = check_write_statement(
            sql, self._compiled, context if context is not None else {}, pretty=self._pretty
        )
        if audit is None:
            return result
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        touched = {f"{result.operation or 'write'}:{result.table}"} if result.table else set()
        delivered = audit.record(
            sql=sql,
            dialect=self._compiled.dialect_name,
            policy_fingerprint=self._fingerprint,
            role=self._role,
            allowed=result.ok,
            violation_codes=(v.code.value for v in result.violations),
            tables=touched,
            duration_ms=elapsed_ms,
            context=context,
        )
        if not delivered and audit.strict and result.ok:
            # Fail closed: a decision that can't be recorded is not an allowance.
            return WriteCheckResult(
                ok=False,
                operation=result.operation,
                table=result.table,
                max_rows=result.max_rows,
                violations=(violation(ViolationCode.AUDIT_FAILURE, "", self._compiled.language),),
            )
        return result

    def explain(self, sql: str, context: Mapping[str, Any] | None = None) -> Explanation:
        """Describe what ``sql`` reads and what the guard does to it, allowed or not.

        Runs the same pass as :meth:`check`, so both always agree, and adds the columns read
        per table, the masks and minimum group sizes that apply. The explanation's text is in
        the Guard's language and includes the bound row filters, so it is meant for users, UIs
        and audit logs rather than for the model.

        Args:
            sql: The SQL written by the model, agent or user.
            context: Values for row-filter placeholders, as in :meth:`check`.
        """
        state = self._analyze(sql)
        self._check_literals(state, context)
        self._call_procedure(state, context)
        # Read the columns before the rewrite replaces filtered tables with derived tables.
        reads = read_columns(state.scopes, state.refs, self._compiled)
        masked, groups = protections(reads, state.refs, self._compiled)
        classes = classes_read(reads, state.refs, self._compiled)
        self._rewrite(state, context)
        result = self._result(state)
        return Explanation(
            ok=result.ok,
            sql=result.sql,
            tables=frozenset(str(ref.name) for ref in state.refs),
            columns=reads.columns,
            unresolved_columns=reads.unresolved,
            masked_columns=masked if result.ok else {},
            aggregate_only=groups if result.ok else {},
            row_filters=dict(state.filters),
            limit=current_limit(state.root) if result.ok and state.root is not None else None,
            violations=result.violations,
            language=self._compiled.language,
            advice=state.advice,
            data_classes=classes if result.ok else {},
        )

    def enforce(self, sql: str, context: Mapping[str, Any] | None = None) -> str:
        """Like :meth:`check`, but return the safe SQL or raise :class:`GuardViolation`."""
        result = self.check(sql, context)
        if not result.ok or result.sql is None:
            raise GuardViolation(result.violations)
        return result.sql

    def wrap(
        self,
        execute: Callable[..., R],
        context_fn: Callable[[], Mapping[str, Any] | None] | None = None,
    ) -> Callable[..., R]:
        """Wrap a function whose first argument is SQL so it only ever receives safe SQL.

        ``context_fn`` is called on every call to get the current user's context.
        """

        @functools.wraps(execute)
        def guarded(sql: str, *args: Any, **kwargs: Any) -> R:
            context = context_fn() if context_fn is not None else None
            return execute(self.enforce(sql, context), *args, **kwargs)

        return guarded

    def _analyze(self, sql: str) -> _State:
        """Steps 1-6: parse the query and collect every violation; nothing is rewritten."""
        if not isinstance(sql, str):
            raise TypeError("sql must be a string")
        compiled = self._compiled
        lang = compiled.language

        try:
            parsed = sqlglot.parse(sql, read=compiled.dialect_name)
        except (SqlglotError, TypeError, ValueError, RecursionError) as exc:
            # Untrusted input never makes check() raise. sqlglot raises TypeError for some
            # malformed calls when unittest or pytest is imported, and deep nesting recurses.
            return _State([violation(ViolationCode.PARSE_ERROR, _first_line(exc), lang)])
        statements = [
            cast(exp.Expression, statement) for statement in parsed if statement is not None
        ]

        if (
            compiled.procedures is not None
            and len(statements) == 1
            and is_procedure_statement(statements[0])
        ):
            return _State([], root=statements[0])

        root, violations = check_statements(statements, lang)
        if root is None:
            return _State(violations)

        if compiled.dialect_name == "postgres":
            keep_at_names(sql, root)
        if compiled.dialect_name == "hana":
            refused = check_hana(sql, root, compiled)
            if refused:
                return _State(refused)

        try:
            read_bare_hints(root, compiled.dialect_name)
            marked = mark_recursion(root, compiled.dialect_name)
            scopes = traverse_scope(root)
        except (SqlglotError, TypeError, ValueError, RecursionError) as exc:
            return _State([violation(ViolationCode.PARSE_ERROR, _first_line(exc), lang)])

        refs, problems = collect_sources(root, scopes, compiled)
        if compiled.dialect_name == "hana" and not problems:
            problems = unchecked_tables(root, [ref.table for ref in refs], compiled)
        problems += check_columns(scopes, compiled)
        problems += check_functions(root, compiled)
        problems += check_engine_reads(root, refs, compiled)
        problems += check_complexity(root, scopes, compiled)
        problems += check_required_filters(refs, compiled)
        masks, mask_problems = plan_masks(scopes, compiled)
        problems += mask_problems
        aggregates, aggregate_problems = check_aggregate_only(refs, compiled)
        problems += aggregate_problems
        advice = analyze(root, scopes, compiled, refs)
        for with_ in marked:
            with_.set("recursive", None)
        if (
            advice is not None
            and compiled.advice.min_score is not None
            and advice.score < compiled.advice.min_score
        ):
            detail = f"score {advice.score}, minimum {compiled.advice.min_score}"
            problems.append(violation(ViolationCode.LOW_QUERY_SCORE, detail, lang))
        return _State(
            problems,
            root=root,
            scopes=scopes,
            refs=refs,
            masks=masks,
            aggregates=aggregates,
            advice=advice,
        )

    def _check_literals(self, state: _State, context: Mapping[str, Any] | None) -> None:
        """Experimental ``literal_check``: refuse sensitive literals in a query that passed."""
        compiled = self._compiled
        root = state.root
        if compiled.literal_check is None or state.violations or root is None:
            return
        if compiled.procedures is not None and is_procedure_statement(root):
            return
        state.violations = check_literals(root, compiled.literal_check, context, compiled.language)

    def _call_procedure(self, state: _State, context: Mapping[str, Any] | None) -> None:
        """Validate a procedure call (``EXEC``/``CALL``) held in ``state.root`` and finish it."""
        root = state.root
        compiled = self._compiled
        if (
            state.violations
            or root is None
            or compiled.procedures is None
            or not is_procedure_statement(root)
        ):
            return
        handled = check_procedure_statement(
            root,
            compiled.procedures,
            compiled.default_schema,
            context if context is not None else {},
            compiled.language,
            compiled.dialect_name,
        )
        if handled is None:
            return
        sql, problems = handled
        state.root = None
        if problems or sql is None:
            state.violations = problems or [
                violation(ViolationCode.PROCEDURE_NOT_ALLOWED, "", compiled.language)
            ]
            return
        state.sql = sql

    def _rewrite(self, state: _State, context: Mapping[str, Any] | None) -> None:
        """Steps 7-9, only for a query without violations: masks, row filters, limit, generate."""
        if state.violations or state.root is None:
            return
        compiled = self._compiled
        apply_masks(state.masks, compiled)
        apply_aggregate_only(state.aggregates)
        applied, problems = apply_filters(
            state.refs, compiled, context if context is not None else {}
        )
        if problems:
            state.violations = problems
            return
        state.filters = applied
        state.root = apply_limit(
            state.root, compiled.max_rows, output_dialect=compiled.output_dialect_name
        )
        state.sql = state.root.sql(
            dialect=writer(compiled.output_dialect_name), pretty=self._pretty
        )

    @staticmethod
    def _result(state: _State) -> CheckResult:
        if state.violations or state.sql is None:
            unique = tuple({(v.code, v.detail): v for v in state.violations}.values())
            return CheckResult(ok=False, violations=unique)
        return CheckResult(
            ok=True,
            sql=state.sql,
            tables=frozenset(str(ref.name) for ref in state.refs),
            applied_filters=tuple(f"{table}: {condition}" for table, condition in state.filters),
        )
