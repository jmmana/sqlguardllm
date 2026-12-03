"""Sensitive data classes (#294): they enforce exactly what the explicit columns enforce."""

from __future__ import annotations

import io
import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from sqlguardllm import Guard, Policy, PolicyError
from sqlguardllm.classes import class_of_name, effective_columns, proposal, to_yaml
from sqlguardllm.cli import main
from sqlguardllm.lint import LintCode, lint_policy
from sqlguardllm.schema import policy_schema

DIALECTS = ("postgres", "mysql", "tsql", "sqlite", "snowflake")
SCHEMA = {
    "customers": ["id", "name", "email", "rfc", "phone"],
    "staff": ["id", "clabe", "dept"],
}
CLASSES = {
    "email": {"action": "mask", "strategy": "partial"},
    "national_id": {"action": "hide"},
    "bank": {"action": "hide"},
}
COLUMNS = {"customers.email": "email", "customers.rfc": "national_id", "staff.clabe": "bank"}


def by_class(dialect: str, **extra: Any) -> Guard:
    return Guard(
        Policy(
            dialect=dialect,
            tables=list(SCHEMA),
            schema=SCHEMA,
            data_classes=CLASSES,
            column_classes=COLUMNS,
            **extra,
        )
    )


def explicit(dialect: str) -> Guard:
    return Guard(
        Policy(
            dialect=dialect,
            tables=list(SCHEMA),
            schema=SCHEMA,
            hidden_columns=["customers.rfc", "staff.clabe"],
            masked_columns={"customers.email": "partial"},
        )
    )


QUERIES = [
    "SELECT name FROM customers",
    "SELECT email FROM customers",
    "SELECT email AS contacto FROM customers",
    "SELECT LOWER(email) FROM customers",
    "SELECT COALESCE(email, 'x') FROM customers",
    "SELECT CASE WHEN email IS NULL THEN 0 ELSE 1 END FROM customers",
    "SELECT rfc FROM customers",
    "SELECT rfc AS r FROM customers",
    "SELECT CAST(rfc AS VARCHAR(20)) FROM customers",
    "SELECT UPPER(rfc) FROM customers",
    "SELECT name || rfc FROM customers",
    "SELECT name FROM customers WHERE rfc = 'x'",
    "SELECT name FROM customers WHERE email LIKE 'a%'",
    "SELECT name FROM customers GROUP BY name, email",
    "SELECT name FROM customers ORDER BY email",
    "SELECT c.name FROM customers c JOIN staff s ON s.clabe = c.rfc",
    "SELECT x FROM (SELECT rfc AS x FROM customers) t",
    "WITH t AS (SELECT rfc FROM customers) SELECT rfc FROM t",
    "SELECT name FROM customers UNION ALL SELECT clabe FROM staff",
    "SELECT ROW_NUMBER() OVER (ORDER BY rfc) FROM customers",
    "SELECT * FROM customers",
    "SELECT * FROM staff",
    "SELECT dept FROM staff",
]


@pytest.mark.parametrize("dialect", DIALECTS)
def test_a_class_enforces_exactly_what_the_explicit_columns_enforce(dialect: str) -> None:
    classed, plain = by_class(dialect), explicit(dialect)
    for sql in QUERIES:
        a, b = classed.check(sql), plain.check(sql)
        assert (a.ok, a.sql, a.codes) == (b.ok, b.sql, b.codes), sql


def test_hidden_and_masked_classes_behave_as_documented() -> None:
    g = by_class("postgres")
    assert g.check("SELECT rfc FROM customers").codes == {
        g.check("SELECT rfc FROM customers").violations[0].code
    }
    assert not g.check("SELECT LOWER(rfc) FROM customers").ok
    masked = g.check("SELECT LOWER(email) FROM customers")
    assert masked.ok and masked.sql is not None and "***" in masked.sql
    assert not g.check("SELECT name FROM customers WHERE email = 'a@b.c'").ok


def test_an_explicit_entry_wins_over_its_class() -> None:
    policy = Policy(
        dialect="postgres",
        tables=list(SCHEMA),
        schema=SCHEMA,
        data_classes=CLASSES,
        column_classes=COLUMNS,
        masked_columns={"customers.rfc": "null"},  # the class says hide
    )
    hidden, masked = effective_columns(policy)
    assert "customers.rfc" not in hidden and masked["customers.rfc"] == "null"
    assert Guard(policy).check("SELECT rfc FROM customers").ok


def test_a_masking_class_without_a_strategy_redacts() -> None:
    policy = Policy(
        dialect="postgres",
        tables=["customers"],
        schema=SCHEMA,
        data_classes={"email": {"action": "mask"}},
        column_classes={"customers.email": "email"},
    )
    assert effective_columns(policy)[1] == {"customers.email": "redact"}


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"data_classes": {"e": {"action": "erase"}}}, "action"),
        ({"data_classes": {"e": {"action": "hide", "strategy": "null"}}}, "no strategy"),
        ({"data_classes": {"e": {"action": "mask", "strategy": "shred"}}}, "strategy"),
        ({"data_classes": {"e": {"action": "hide", "extra": 1}}}, "only action and strategy"),
        ({"data_classes": {"bad name": {"action": "hide"}}}, "invalid data class name"),
        ({"data_classes": "email"}, "data_classes must map"),
        ({"column_classes": {"customers.email": "ghost"}}, "undefined class"),
        (
            {
                "data_classes": {"e": {"action": "hide"}},
                "column_classes": {"email": "e"},
            },
            "table.column",
        ),
        ({"not_sensitive": {"customers.email": ""}}, "non-empty string"),
        ({"not_sensitive": {"email": "why"}}, "table.column"),
        (
            {
                "data_classes": {"e": {"action": "hide"}},
                "column_classes": {"customers.email": "e"},
                "not_sensitive": {"customers.email": "reviewed"},
            },
            "both classified and not_sensitive",
        ),
    ],
)
def test_bad_class_sections_are_policy_errors(fields: dict[str, Any], message: str) -> None:
    with pytest.raises(PolicyError, match=message):
        Policy(dialect="postgres", tables=["customers"], **fields)


def test_the_hash_class_needs_a_dialect_that_has_it() -> None:
    with pytest.raises(PolicyError, match="hash"):
        Guard(
            Policy(
                dialect="sqlite",
                tables=["customers"],
                data_classes={"email": {"action": "mask", "strategy": "hash"}},
                column_classes={"customers.email": "email"},
            )
        )


# --- reporting ---------------------------------------------------------------------------


def test_explain_reports_the_classes_a_query_reads() -> None:
    g = by_class("postgres")
    explanation = g.explain("SELECT name, email FROM customers")
    assert explanation.data_classes == {"email": ("customers.email",)}
    assert explanation.to_dict()["data_classes"] == {"email": ["customers.email"]}
    star = g.explain("SELECT * FROM staff WHERE dept = 'x'")
    assert star.data_classes == {} and not star.ok
    assert "data_classes" not in g.explain("SELECT name FROM customers").to_dict()


def test_a_policy_without_classes_reports_nothing_new() -> None:
    g = Guard(Policy(dialect="postgres", tables=["customers"]))
    assert "data_classes" not in g.explain("SELECT name FROM customers").to_dict()


# --- lint --------------------------------------------------------------------------------


def lint_codes(**fields: Any) -> list[str]:
    policy = Policy(dialect="postgres", tables=list(SCHEMA), schema=SCHEMA, **fields)
    return [f.code.value for f in lint_policy(policy).warnings]


def test_lint_warns_about_an_unprotected_sensitive_column() -> None:
    assert LintCode.SENSITIVE_COLUMN_EXPOSED.value in lint_codes()


def test_a_classified_column_is_protected_for_lint() -> None:
    codes = lint_codes(data_classes=CLASSES, column_classes=COLUMNS)
    assert codes.count("sensitive-column-exposed") == 1  # only customers.phone is left


def test_a_reviewed_column_is_not_flagged() -> None:
    cleared = {f"customers.{c}": "reviewed" for c in ("email", "rfc", "phone")}
    cleared["staff.clabe"] = "reviewed"
    assert "sensitive-column-exposed" not in lint_codes(not_sensitive=cleared)


# --- classify ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("column", "expected"),
    [
        ("email", "email"),
        ("user_email", "email"),
        ("correo", "email"),
        ("telefono", "phone"),
        ("phone_number", "phone"),
        ("curp", "national_id"),
        ("RFC", "national_id"),
        ("ssn", "national_id"),
        ("clabe", "bank_account"),
        ("iban", "bank_account"),
        ("card_number", "card_number"),
        ("password_hash", "credential"),
        ("api_key", "credential"),
        ("email_verified", None),
        ("card_type", None),
        ("created_at", None),
        ("name", None),
        ("id", None),
    ],
)
def test_names_point_to_a_class(column: str, expected: str | None) -> None:
    assert class_of_name(column) == expected


def test_proposal_skips_what_the_policy_already_decides() -> None:
    schema = {
        "customers": ("email", "rfc", "phone"),
        "network_docs": ("rfc_number",),
    }
    full = proposal(schema)
    assert set(full["column_classes"]) == {
        "customers.email",
        "customers.rfc",
        "customers.phone",
        "network_docs.rfc_number",
    }
    policy = Policy(
        dialect="postgres",
        tables=list(schema),
        hidden_columns=["customers.rfc"],
        data_classes={"phone": {"action": "hide"}},
        column_classes={"customers.phone": "phone"},
        not_sensitive={"network_docs.rfc_number": "IETF RFC number"},
    )
    assert set(proposal(schema, policy)["column_classes"]) == {"customers.email"}


def test_the_proposed_patch_is_a_valid_policy() -> None:
    yaml = pytest.importorskip("yaml")
    patch = proposal({"customers": ("id", "email", "rfc")})
    loaded = yaml.safe_load(to_yaml(patch))
    policy = Policy.from_dict({"dialect": "postgres", "tables": ["customers"], **loaded})
    hidden, masked = effective_columns(policy)
    assert hidden == {"customers.rfc"} and masked == {"customers.email": "partial"}


def test_an_empty_proposal_says_so() -> None:
    assert "No column name points" in to_yaml(proposal({"t": ("id", "name")}))


def run_cli(*args: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    return main(list(args), stdout=out, stderr=err), out.getvalue(), err.getvalue()


@pytest.fixture
def database(tmp_path: Path) -> str:
    path = tmp_path / "a.db"
    with sqlite3.connect(path) as conn:
        conn.executescript(
            "CREATE TABLE customers (id INT, email TEXT, email_verified INT, rfc TEXT);"
            "CREATE TABLE network_docs (rfc_number INT);"
            "INSERT INTO customers VALUES (1, 'secret-value-123@x.test', 1, 'XAXX010101000');"
        )
    conn.close()
    return f"sqlite:///{path}"


def test_classify_reads_names_and_never_a_value(database: str) -> None:
    code, out, err = run_cli("classify", "--db", database)
    assert code == 0, err
    assert "customers.email: email" in out and "customers.rfc: national_id" in out
    assert "email_verified" not in out
    assert "secret-value-123" not in out and "XAXX010101000" not in out


def test_classify_json_and_policy_filter(database: str, tmp_path: Path) -> None:
    policy = tmp_path / "p.json"
    policy.write_text(
        json.dumps(
            {
                "dialect": "sqlite",
                "tables": ["customers", "network_docs"],
                "hidden_columns": ["customers.rfc"],
                "not_sensitive": {"network_docs.rfc_number": "IETF RFC number"},
            }
        )
    )
    code, out, _ = run_cli(
        "classify", "--db", database, "--format", "json", "--policy", str(policy)
    )
    assert code == 0
    assert json.loads(out)["column_classes"] == {"customers.email": "email"}


def test_classify_reports_a_database_it_cannot_read() -> None:
    code, _out, err = run_cli("classify", "--db", "sqlite:////nonexistent/dir/x.db")
    assert code == 2 and "cannot" in err and "Traceback" not in err


# --- schema and files --------------------------------------------------------------------


def test_the_policy_schema_describes_the_classes() -> None:
    props = policy_schema()["properties"]
    assert props["data_classes"]["additionalProperties"]["required"] == ["action"]
    assert "column_classes" in props and "not_sensitive" in props


def test_policy_files_accept_classes(tmp_path: Path) -> None:
    path = tmp_path / "p.yaml"
    path.write_text(
        "dialect: postgres\ntables: [customers]\nschema: {customers: [id, email]}\n"
        "data_classes:\n  email: {action: mask, strategy: partial}\n"
        "column_classes:\n  customers.email: email\n"
    )
    guard = Guard(Policy.from_file(path))
    assert guard.explain("SELECT email FROM customers").data_classes == {
        "email": ("customers.email",)
    }


def test_the_mcp_explain_tool_reports_the_classes(database: str) -> None:
    anyio = pytest.importorskip("anyio")
    pytest.importorskip("mcp")
    from mcp import Client  # noqa: PLC0415

    from sqlguardllm.mcp_server import create_server  # noqa: PLC0415

    server = create_server(
        Policy(
            dialect="sqlite",
            tables=["customers"],
            schema={"customers": ["id", "email"]},
            data_classes={"email": {"action": "mask", "strategy": "partial"}},
            column_classes={"customers.email": "email"},
        ),
        database,
    )

    async def go() -> Any:
        async with Client(server) as client:
            return await client.call_tool("explain_query", {"sql": "SELECT email FROM customers"})

    data = anyio.run(go).structured_content
    assert data["ok"] is True and data["data_classes"] == {"email": ["customers.email"]}
