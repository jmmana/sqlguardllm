"""Stored procedures: an allowlist of calls with typed, named parameters."""

from __future__ import annotations

import datetime
import re
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlglot import exp

from sqlguardllm.messages import violation
from sqlguardllm.result import Violation, ViolationCode
from sqlguardllm.rules import row_filters
from sqlguardllm.rules.row_filters import ContextError

_MAX_BOUND_TEXT = 4096
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
_DATETIME_RE = re.compile(r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2}(\.\d{1,7})?)?")
_IDENT = r"[A-Za-z_][A-Za-z0-9_$#]*"
_QUALIFIED = re.compile(rf"^\s*({_IDENT}(?:\s*\.\s*{_IDENT}){{0,2}})\s*\(")
_NAMED_ARG = re.compile(rf"^\s*(@?{_IDENT})\s*=>?\s*")
_NUMBER = re.compile(r"^-?\d+(?:\.\d+)?")
_BIND = re.compile(r"\{([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\}")
_TYPE_ALIASES = {
    "int": "int",
    "integer": "int",
    "bigint": "int",
    "smallint": "int",
    "tinyint": "int",
    "number": "int",
    "float": "float",
    "real": "float",
    "double": "float",
    "decimal": "float",
    "numeric": "float",
    "bit": "bool",
    "bool": "bool",
    "boolean": "bool",
    "date": "date",
    "datetime": "date",
    "datetime2": "date",
    "timestamp": "date",
}
_TEXT_TYPES = ("varchar", "nvarchar", "char", "nchar", "text", "varchar2", "nvarchar2", "string")


@dataclass(frozen=True)
class ProcParam:
    """One parameter: a literal type, or a template bound from the context."""

    name: str
    kind: str  # "int", "float", "bool", "date", "text" or "bind"
    bind_template: str | None = None


@dataclass(frozen=True)
class ProcRules:
    params: Mapping[str, ProcParam]
    name: str = ""


def _kind_of(type_name: str) -> str | None:
    base = re.sub(r"\(.*\)", "", type_name).strip().lower()
    if base in _TEXT_TYPES:
        return "text"
    return _TYPE_ALIASES.get(base)


def _norm_param(name: str) -> str:
    return name.lstrip("@").lower()


def _norm_proc(name: str) -> str:
    """Case-folded policy key; the canonical spelling is kept in ``ProcRules.name``."""
    return ".".join(part.strip().lower() for part in name.split("."))


def compile_procedures(
    raw: Mapping[str, Mapping[str, Any]], default_schema: str | None
) -> dict[str, ProcRules]:
    """Normalize the policy's ``procedures`` mapping. Raises ``ValueError`` when invalid."""
    out: dict[str, ProcRules] = {}
    for proc_name, spec in raw.items():
        params: dict[str, ProcParam] = {}
        declared = spec.get("params", {}) if isinstance(spec, Mapping) else {}
        for pname, pspec in declared.items():
            key = _norm_param(pname)
            if key in params:
                raise ValueError(f"procedures[{proc_name!r}].{pname}: duplicate parameter")
            if isinstance(pspec, Mapping):
                template = pspec.get("bind")
                if not isinstance(template, str) or not _BIND.search(template):
                    raise ValueError(f"procedures[{proc_name!r}].{pname}: bind needs a placeholder")
                params[key] = ProcParam(key, "bind", template)
            elif isinstance(pspec, str):
                kind = _kind_of(pspec)
                if kind is None:
                    raise ValueError(f"procedures[{proc_name!r}].{pname}: unknown type {pspec!r}")
                params[key] = ProcParam(key, kind)
            else:
                raise ValueError(f"procedures[{proc_name!r}].{pname}: invalid parameter spec")
        key = _norm_proc(proc_name)
        if key in out:
            raise ValueError(f"procedures[{proc_name!r}]: duplicate procedure")
        out[key] = ProcRules(params, proc_name.strip())
    return out


def _bad(detail: str, language: str) -> list[Violation]:
    return [violation(ViolationCode.PROCEDURE_PARAM_INVALID, detail, language)]


def _lookup(
    name: str, procedures: Mapping[str, ProcRules], default_schema: str | None
) -> ProcRules | None:
    key = _norm_proc(name)
    if key in procedures:
        return procedures[key]
    if "." not in key and default_schema:
        return procedures.get(f"{default_schema.lower()}.{key}")
    return None


def _check_value(node: exp.Expression, param: ProcParam) -> exp.Expression | None:
    """Validate a parsed literal against the declared type; return the normalized node."""
    kind = param.kind
    if isinstance(node, exp.Neg) and isinstance(node.this, exp.Literal):
        inner = node.this
        if inner.is_string or kind not in ("int", "float"):
            return None
        if kind == "int" and not re.fullmatch(r"\d+", inner.name):
            return None
        if kind == "float" and not _NUMBER.fullmatch(inner.name):
            return None
        return exp.Literal.number(f"-{inner.name}")
    if isinstance(node, exp.Literal):
        if node.is_string:
            if kind == "text":
                if len(node.name) > _MAX_BOUND_TEXT:
                    return None
                return exp.Literal.string(node.name)
            if kind == "date":
                if _DATE_RE.fullmatch(node.name):
                    try:
                        parsed = datetime.date.fromisoformat(node.name)
                    except ValueError:
                        return None
                    return exp.Literal.string(parsed.isoformat())
                if _DATETIME_RE.fullmatch(node.name):
                    try:
                        datetime.date.fromisoformat(node.name[:10])
                    except ValueError:
                        return None
                    return exp.Literal.string(node.name)
            return None
        if kind == "int":
            return node.copy() if re.fullmatch(r"\d+", node.name) else None
        if kind == "float":
            if not _NUMBER.fullmatch(node.name):
                return None
            try:
                Decimal(node.name)
            except InvalidOperation:
                return None
            return node.copy()
        if kind == "bool" and node.name in ("0", "1"):
            return node.copy()
        return None
    if isinstance(node, exp.National):
        # keep the N prefix: dropping it would turn a Unicode value into the database's code page
        return node.copy() if kind == "text" else None
    if isinstance(node, exp.Boolean):
        return node.copy() if kind == "bool" else None
    return None


def _bound_literal(param: ProcParam, context: Any) -> exp.Expression:
    """Inject a context-bound parameter as a typed literal (reuses the row-filter binder)."""
    assert param.bind_template is not None
    match = _BIND.fullmatch(param.bind_template.strip())
    if match is None:
        raise ContextError(ViolationCode.INVALID_CONTEXT, param.bind_template)
    path = match.group(1)
    value = row_filters._resolve(context, path)
    if value is row_filters._MISSING:
        raise ContextError(ViolationCode.MISSING_CONTEXT, f"{{{path}}}")
    if value is None or not isinstance(value, (bool, int, float, str)):
        raise ContextError(ViolationCode.INVALID_CONTEXT, f"{{{path}}} (not a scalar)")
    if isinstance(value, str) and len(value) > _MAX_BOUND_TEXT:
        raise ContextError(ViolationCode.INVALID_CONTEXT, f"{{{path}}} (too long)")
    return row_filters._literal(value, path)


def _finish(  # noqa: PLR0917
    proc_name: str,
    given: dict[str, exp.Expression],
    rules: ProcRules,
    context: Any,
    language: str,
    dialect_name: str,
    style: str,
) -> tuple[str | None, list[Violation]]:
    problems: list[Violation] = []
    final: dict[str, exp.Expression] = {}
    proc_name = rules.name or proc_name
    for key, node in given.items():
        param = rules.params.get(key)
        if param is None:
            problems += _bad(f"{key}: not a parameter of {proc_name}", language)
            continue
        if param.kind == "bind":
            problems += _bad(f"{key}: set by the context, not by the query", language)
            continue
        checked = _check_value(node, param)
        if checked is None:
            problems += _bad(f"{key}: value does not match {param.kind}", language)
            continue
        final[key] = checked
    for key, param in rules.params.items():
        if param.kind == "bind":
            try:
                final[key] = _bound_literal(param, context)
            except ContextError as problem:
                if problem.code == ViolationCode.INVALID_CONTEXT:
                    problems += _bad(f"{key}: {problem.detail}", language)
                else:
                    problems.append(violation(problem.code, problem.detail, language))
        elif key not in final and not any(p.detail.startswith(f"{key}:") for p in problems):
            problems += _bad(f"{key}: required parameter missing", language)
    if problems:
        return None, problems
    ordered = [(key, final[key]) for key in rules.params]
    if style == "exec":
        args = ", ".join(f"@{k} = {v.sql(dialect=dialect_name)}" for k, v in ordered)
        return f"EXEC {proc_name}" + (f" {args}" if args else ""), []
    args = ", ".join(f"{k} => {v.sql(dialect=dialect_name)}" for k, v in ordered)
    return f"CALL {proc_name}({args})", []


def check_execute(  # noqa: PLR0917
    node: exp.Execute,
    procedures: Mapping[str, ProcRules],
    default_schema: str | None,
    context: Any,
    language: str,
    dialect_name: str,
) -> tuple[str | None, list[Violation]]:
    """Validate a T-SQL ``EXEC`` against the procedure allowlist."""
    extra = [
        key for key, value in node.args.items() if key not in ("this", "expressions") and value
    ]
    if extra:
        return None, [
            violation(
                ViolationCode.PROCEDURE_NOT_ALLOWED,
                f"unsupported EXEC clause: {extra[0]}",
                language,
            )
        ]
    target = node.this
    if not isinstance(target, exp.Table) or isinstance(target.this, exp.Parameter):
        return None, [violation(ViolationCode.PROCEDURE_NOT_ALLOWED, "dynamic SQL", language)]
    if not isinstance(target.this, exp.Identifier) or target.args.get("catalog"):
        return None, [violation(ViolationCode.PROCEDURE_NOT_ALLOWED, target.sql(), language)]
    parts = [part for part in (target.args.get("db"), target.this) if part is not None]
    if not all(isinstance(part, exp.Identifier) for part in parts):
        return None, [violation(ViolationCode.PROCEDURE_NOT_ALLOWED, target.sql(), language)]
    proc_name = ".".join(part.name for part in parts)
    if proc_name.lower() in ("sp_executesql", "sp_execute", "xp_cmdshell"):
        return None, [violation(ViolationCode.PROCEDURE_NOT_ALLOWED, proc_name, language)]
    rules = _lookup(proc_name, procedures, default_schema)
    if rules is None:
        return None, [violation(ViolationCode.PROCEDURE_NOT_ALLOWED, proc_name, language)]
    canon = rules.name.split(".")
    flags = [bool(part.args.get("quoted")) for part in parts]
    spelled = [part.name for part in parts]
    # a quoted part must match the policy spelling exactly; unquoted ones case-insensitively
    for index, (text, quoted) in enumerate(zip(reversed(spelled), reversed(flags), strict=False)):
        expected = canon[-1 - index] if index < len(canon) else None
        if expected is not None and quoted and text != expected:
            return None, [violation(ViolationCode.PROCEDURE_NOT_ALLOWED, proc_name, language)]
    given: dict[str, exp.Expression] = {}
    for arg in node.expressions:
        if not (
            isinstance(arg, exp.EQ)
            and isinstance(arg.this, exp.Parameter)
            and isinstance(arg.this.this, exp.Var)
        ):
            return None, _bad("named parameters only (@name = value)", language)
        key = _norm_param(arg.this.this.name)
        if key in given:
            return None, _bad(f"{key}: given twice", language)
        given[key] = arg.expression
    return _finish(proc_name, given, rules, context, language, dialect_name, "exec")


def _split_args(text: str) -> list[str] | None:
    """Split a CALL argument list on top-level commas; ``None`` when it is malformed."""
    args: list[str] = []
    current: list[str] = []
    quote = False
    i = 0
    while i < len(text):
        char = text[i]
        if quote:
            current.append(char)
            if char == "'":
                if i + 1 < len(text) and text[i + 1] == "'":
                    current.append("'")
                    i += 1
                else:
                    quote = False
        elif char == "'":
            quote = True
            current.append(char)
        elif char in "();":
            return None
        elif char == ",":
            args.append("".join(current).strip())
            current = []
        else:
            current.append(char)
        i += 1
    if quote:
        return None
    last = "".join(current).strip()
    if last or args:
        args.append(last)
    return args


def check_call(  # noqa: PLR0917
    node: exp.Command,
    procedures: Mapping[str, ProcRules],
    default_schema: str | None,
    context: Any,
    language: str,
    dialect_name: str,
) -> tuple[str | None, list[Violation]]:
    """Validate a PostgreSQL-style ``CALL schema.proc(name => value, ...)``."""
    body = node.expression
    text = body.name if isinstance(body, exp.Expression) else str(body or "")
    if any(token in text for token in ("\\", "$", "--", "/*")):
        return None, [violation(ViolationCode.PROCEDURE_NOT_ALLOWED, "ambiguous syntax", language)]
    match = _QUALIFIED.match(text)
    stripped = text.rstrip()
    if match is None or not stripped.endswith(")"):
        return None, [violation(ViolationCode.PROCEDURE_NOT_ALLOWED, "malformed CALL", language)]
    proc_name = re.sub(r"\s+", "", match.group(1))
    rules = _lookup(proc_name, procedures, default_schema)
    if rules is None:
        return None, [violation(ViolationCode.PROCEDURE_NOT_ALLOWED, proc_name, language)]
    args = _split_args(stripped[match.end() : -1])
    if args is None:
        return None, _bad("malformed argument list", language)
    given: dict[str, exp.Expression] = {}
    for arg in args:
        named = _NAMED_ARG.match(arg)
        if named is None:
            return None, _bad("named parameters only (name => value)", language)
        key = _norm_param(named.group(1))
        raw = arg[named.end() :].strip()
        if not raw or key in given:
            return None, _bad(f"{key}: missing or repeated value", language)
        value = _parse_value(raw, dialect_name)
        if value is None:
            return None, _bad(f"{key}: only literal values are allowed", language)
        given[key] = value
    return _finish(proc_name, given, rules, context, language, dialect_name, "call")


def _parse_value(raw: str, dialect_name: str) -> exp.Expression | None:
    """Parse one literal argument; anything that is not a plain literal is ``None``."""
    if raw.startswith("'") and raw.endswith("'") and len(raw) >= 2:
        inner = raw[1:-1]
        if "'" in inner.replace("''", ""):
            return None
        return exp.Literal.string(inner.replace("''", "'"))
    if _NUMBER.fullmatch(raw):
        return exp.Literal.number(raw)
    if raw.lower() in ("true", "false"):
        return exp.Boolean(this=raw.lower() == "true")
    return None


def is_procedure_statement(node: exp.Expression) -> bool:
    """True for the statement shapes this module decides: ``EXEC`` and ``CALL``."""
    if isinstance(node, (exp.Execute, exp.ExecuteSql)):
        return True
    return isinstance(node, exp.Command) and str(node.this).upper() == "CALL"


def check_procedure_statement(  # noqa: PLR0917
    node: exp.Expression,
    procedures: Mapping[str, ProcRules],
    default_schema: str | None,
    context: Any,
    language: str,
    dialect_name: str,
) -> tuple[str | None, list[Violation]]:
    """Dispatch a procedure statement; anything not understood is rejected (fail closed)."""
    if isinstance(node, exp.Execute):
        return check_execute(node, procedures, default_schema, context, language, dialect_name)
    if isinstance(node, exp.Command):
        return check_call(node, procedures, default_schema, context, language, dialect_name)
    return None, [violation(ViolationCode.PROCEDURE_NOT_ALLOWED, "dynamic SQL", language)]
