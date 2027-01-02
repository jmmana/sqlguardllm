"""JSON Schemas of policy and policy-set files, for editors and CI.

The published copies live in ``schema/`` and are regenerated with
``sqlguardllm schema > schema/policy.schema.json``,
``sqlguardllm schema --policy-set > schema/policy-set.schema.json`` and
``sqlguardllm schema --cases > schema/policy-tests.schema.json``; tests keep them in sync.
"""

from __future__ import annotations

from dataclasses import fields
from typing import Any

from sqlguardllm.advice import FINDING_CODES
from sqlguardllm.lint import LintCode
from sqlguardllm.policy import MASK_STRATEGIES, Policy
from sqlguardllm.result import ViolationCode

SCHEMA_ID = "https://raw.githubusercontent.com/jmmana/sqlguardllm/main/schema/policy.schema.json"
POLICY_SET_SCHEMA_ID = (
    "https://raw.githubusercontent.com/jmmana/sqlguardllm/main/schema/policy-set.schema.json"
)

_STRINGS: dict[str, Any] = {"type": "array", "items": {"type": "string", "minLength": 1}}
_NULLABLE_STRINGS: dict[str, Any] = {"type": ["array", "null"], "items": {"type": "string"}}
_LIMIT: dict[str, Any] = {"type": ["integer", "null"], "minimum": 0}

_PROPERTIES: dict[str, dict[str, Any]] = {
    "dialect": {
        "type": "string",
        "minLength": 1,
        "description": "Dialect of the SQL to check: postgres, mysql, tsql, oracle, sqlite…",
    },
    "tables": {
        **_NULLABLE_STRINGS,
        "description": "Allowlisted tables, optionally qualified (sales.customers). null "
        "disables the allowlist, which is not recommended.",
    },
    "hidden_columns": {
        **_STRINGS,
        "description": "Columns that may never be referenced, as table.column.",
    },
    "row_filters": {
        "type": "object",
        "additionalProperties": {"type": "string", "minLength": 1},
        "description": "Table → boolean SQL condition with {context.path} placeholders. The only "
        "subquery accepted is column IN (SELECT key FROM parent_table), which applies "
        "the parent's filter.",
    },
    "max_rows": {
        "type": ["integer", "null"],
        "minimum": 1,
        "description": "Maximum rows a query may return. null disables the limit.",
    },
    "default_schema": {
        "type": ["string", "null"],
        "description": "Schema assumed for unqualified table references.",
    },
    "denied_functions": {
        **_NULLABLE_STRINGS,
        "description": "Replaces the built-in denylist for the dialect when given.",
    },
    "extra_denied_functions": {**_STRINGS, "description": "Added to the denylist."},
    "function_policy": {
        "enum": ["denylist", "allowlist"],
        "description": "denylist (default) or allowlist.",
    },
    "allowed_functions": {
        **_NULLABLE_STRINGS,
        "description": 'Functions allowed when function_policy is "allowlist".',
    },
    "max_joins": {**_LIMIT, "description": "Maximum joins in the whole query."},
    "max_subquery_depth": {
        **_LIMIT,
        "description": "Maximum nesting of subqueries, derived tables and CTEs.",
    },
    "forbid_cartesian": {
        "type": "boolean",
        "description": "Reject CROSS JOIN and comma joins with no linking equality in WHERE.",
    },
    "required_filters": {
        "type": "object",
        "additionalProperties": {**_STRINGS, "minItems": 1},
        "description": "Table → columns; every read of the table must filter on one of them.",
    },
    "output_dialect": {
        "type": ["string", "null"],
        "description": "Generate the rewritten SQL in this dialect instead of dialect.",
    },
    "masked_columns": {
        "type": "object",
        "additionalProperties": {"enum": list(MASK_STRATEGIES)},
        "description": "table.column → mask. Selectable but masked; never usable in filters, "
        "joins, grouping or ordering.",
    },
    "aggregate_only": {
        "type": "object",
        "additionalProperties": {"type": "integer", "minimum": 2},
        "description": "Table → minimum group size k: only aggregates, groups of at least k rows.",
    },
    "schema": {
        "type": ["object", "null"],
        "additionalProperties": {**_STRINGS, "minItems": 1},
        "description": "Table → columns. Lets * over a table with masked columns be expanded.",
    },
    "untrusted_columns": {
        **_STRINGS,
        "description": "Columns whose values may carry instructions, as table.column. "
        "Reading one taints the MCP session.",
    },
    "sensitive_tables": {
        **_STRINGS,
        "description": "Tables a tainted session can't read.",
    },
    "on_tainted": {
        "enum": ["deny"],
        "description": "What happens to a sensitive-table query in a tainted session: deny.",
    },
    "writes": {
        "type": ["object", "null"],
        "additionalProperties": False,
        "required": ["tables"],
        "properties": {
            "tables": {
                "type": "object",
                "minProperties": 1,
                "additionalProperties": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "update": {**_STRINGS, "description": "Columns an UPDATE may set."},
                        "insert": {"type": "boolean"},
                        "delete": {"type": "boolean"},
                    },
                },
                "description": "Table → the writes it accepts: update (columns), insert, delete.",
            },
            "max_rows": {"type": "integer", "minimum": 1},
            "require_where": {"type": "boolean"},
            "approval": {"enum": ["required", "none"]},
        },
        "description": "Enables Guard.check_write: single-table INSERT, UPDATE and DELETE. "
        "null keeps every write rejected.",
    },
    "procedures": {
        "type": "object",
        "minProperties": 1,
        "description": "Stored procedures a call may target. Each key is a procedure name; params "
        "maps a parameter name to a SQL type (int, float, bool, date, varchar(n)...) or "
        '{bind: "{user.x}"} to inject a value from the context. Without it every EXEC and CALL '
        "is rejected.",
        "additionalProperties": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "params": {
                    "type": "object",
                    "additionalProperties": {
                        "oneOf": [
                            {"type": "string", "minLength": 1},
                            {
                                "type": "object",
                                "additionalProperties": False,
                                "required": ["bind"],
                                "properties": {"bind": {"type": "string", "minLength": 1}},
                            },
                        ]
                    },
                }
            },
        },
    },
    "context_from_claims": {
        "type": "object",
        "propertyNames": {"pattern": r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$"},
        "additionalProperties": {"type": "string", "pattern": r"\S"},
        "description": "Experimental. Only read by sqlguardllm mcp --auth oidc: context path "
        "(user.tenant_id) to claim of the verified access token. The key role names the claim "
        "that selects the role of a policy set. A missing claim leaves the value out "
        "(missing_context).",
    },
    "data_classes": {
        "type": ["object", "null"],
        "propertyNames": {"pattern": "^[A-Za-z][A-Za-z0-9_]*$"},
        "additionalProperties": {
            "type": "object",
            "additionalProperties": False,
            "required": ["action"],
            "properties": {
                "action": {"enum": ["hide", "mask"]},
                "strategy": {"enum": list(MASK_STRATEGIES)},
            },
        },
        "description": "Experimental. Kinds of sensitive data and what happens to them. They "
        "compile into hidden_columns and masked_columns; an explicit entry there wins.",
    },
    "literal_check": {
        "type": ["object", "null"],
        "additionalProperties": False,
        "minProperties": 1,
        "properties": {
            "classes": {
                "type": "array",
                "items": {
                    "enum": [
                        "national_id",
                        "card_number",
                        "email",
                        "phone",
                        "bank_account",
                        "credential",
                    ]
                },
            },
            "values": {"type": "array", "items": {"type": "string", "minLength": 4}},
            "context_keys": _STRINGS,
        },
        "description": "Experimental. Refuse (sensitive_literal) a query with a string or number "
        "literal that looks like one of the classes or equals a declared sensitive value "
        "(values, or the context values at context_keys). The literal is never echoed.",
    },
    "column_classes": {
        "type": ["object", "null"],
        "additionalProperties": {"type": "string", "pattern": r"\S"},
        "description": "Experimental. table.column -> a class defined in data_classes.",
    },
    "not_sensitive": {
        "type": ["object", "null"],
        "additionalProperties": {"type": "string", "pattern": r"\S"},
        "description": "Experimental. table.column -> why a column that looks sensitive is not. "
        "Only the linter reads it.",
    },
    "advice": {
        "type": ["object", "null"],
        "additionalProperties": False,
        "properties": {
            "enabled": {"type": "boolean"},
            "small_tables": {**_STRINGS, "description": "Tables where no-filter does not apply."},
            "weights": {
                "type": "object",
                "propertyNames": {"enum": list(FINDING_CODES)},
                "additionalProperties": {"type": "integer", "minimum": 0, "maximum": 100},
                "description": "Finding code to penalty, overriding the default.",
            },
            "warn_below": {"type": ["integer", "null"], "minimum": 1, "maximum": 100},
            "min_score": {"type": ["integer", "null"], "minimum": 1, "maximum": 100},
        },
        "description": "Experimental. Opt-in query advice: findings and a 1-100 score for "
        "allowed but wasteful queries. It never changes the decision unless min_score is set.",
    },
    "lint_suppress": {
        "type": "object",
        "propertyNames": {"enum": [code.value for code in LintCode]},
        "additionalProperties": {"type": "string", "pattern": r"\S"},
        "description": "sqlguardllm lint warning code → why it doesn't apply to this policy. "
        "Only the linter reads it.",
    },
}


def policy_schema() -> dict[str, Any]:
    """The JSON Schema (draft 2020-12) of a policy file."""
    names = [f.name for f in fields(Policy)]
    missing = sorted(set(names) - set(_PROPERTIES))
    if missing:  # pragma: no cover - guarded by tests
        raise RuntimeError(f"schema is missing policy fields: {', '.join(missing)}")
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": SCHEMA_ID,
        "title": "sqlguardllm policy",
        "description": "What SQL written by an untrusted source may do. "
        "See https://github.com/jmmana/sqlguardllm/blob/main/docs/DESIGN.md",
        "type": "object",
        "required": ["dialect"],
        "additionalProperties": False,
        "properties": {name: _PROPERTIES[name] for name in names},
    }


def policy_set_schema() -> dict[str, Any]:
    """The JSON Schema (draft 2020-12) of a policy-set file: ``base`` plus ``roles``.

    Built from :func:`policy_schema`, so new policy keys show up here too. Under ``add``,
    every list or mapping key of a policy is accepted.
    """
    policy = {key: value for key, value in policy_schema().items() if key not in ("$schema", "$id")}
    properties: dict[str, dict[str, Any]] = policy["properties"]
    additions: dict[str, dict[str, Any]] = {}
    for name, prop in properties.items():
        if name == "writes":  # one block that is replaced as a whole, never extended
            continue
        kinds = prop.get("type")
        kinds = kinds if isinstance(kinds, list) else [kinds]
        for kind in ("array", "object"):
            if kind in kinds:
                additions[name] = {
                    **prop,
                    "type": kind,
                    "description": f"Added to the inherited {name}.",
                }
    role = {
        "type": ["object", "null"],
        "description": "Changes to the parent policy: a key set here replaces the inherited "
        "value; keys under add extend inherited lists and mappings.",
        "additionalProperties": False,
        "properties": {
            "extends": {
                "type": "string",
                "minLength": 1,
                "description": "Role to start from. Without it, the role starts from base.",
            },
            "add": {
                "type": "object",
                "additionalProperties": False,
                "properties": additions,
                "description": "Joined to inherited lists, merged into inherited mappings.",
            },
            **properties,
        },
    }
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": POLICY_SET_SCHEMA_ID,
        "title": "sqlguardllm policy set",
        "description": "A base policy and roles that change it. "
        "See https://github.com/jmmana/sqlguardllm/blob/main/docs/DESIGN.md",
        "type": "object",
        "required": ["base"],
        "additionalProperties": False,
        "properties": {
            "base": {"$ref": "#/$defs/policy", "description": "The policy every role starts from."},
            "roles": {
                "type": "object",
                "propertyNames": {"minLength": 1},
                "additionalProperties": {"$ref": "#/$defs/role"},
                "description": "Role name → changes to its parent policy.",
            },
        },
        "$defs": {"policy": policy, "role": role},
    }


def policy_tests_schema() -> dict[str, Any]:
    """The JSON Schema (draft 2020-12) of a policy test cases file."""
    non_blank = {"type": "string", "pattern": r"\S"}
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "https://raw.githubusercontent.com/jmmana/sqlguardllm/main/schema/policy-tests.schema.json",
        "title": "sqlguardllm policy test cases",
        "type": "object",
        "required": ["cases"],
        "additionalProperties": False,
        "properties": {
            "cases": {
                "type": "array",
                "minItems": 1,
                "items": {
                    "type": "object",
                    "required": ["sql", "expect"],
                    "additionalProperties": False,
                    "properties": {
                        "name": non_blank,
                        "sql": non_blank,
                        "role": {**non_blank, "description": "Required when testing a policy set."},
                        "context": {"type": "object", "description": "Values for row filters."},
                        "expect": {"enum": ["allow", "reject"]},
                        "violation": {"enum": [code.value for code in ViolationCode]},
                        "sql_contains": {
                            "type": "string",
                            "minLength": 1,
                            "description": "A literal, case-sensitive substring of rewritten SQL.",
                        },
                    },
                    "if": {"properties": {"expect": {"const": "allow"}}},
                    "then": {"not": {"required": ["violation"]}},
                    "else": {"not": {"required": ["sql_contains"]}},
                },
            },
        },
    }
