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


# --- value validators and Spanish / Mexican names (#294) ----------------------------------

from sqlguardllm.classes import (  # noqa: E402
    MAX_SAMPLE,
    _read_only,
    clabe,
    class_of_values,
    iban,
    luhn,
)


@pytest.mark.parametrize(
    ("check", "good", "bad"),
    [
        (
            luhn,
            ["4111111111111111", "5500005555555559", "4111 1111 1111 1111"],
            ["4111111111111112", "1234", "abcd"],
        ),
        (clabe, ["002010077777777771"], ["002010077777777772", "00201007777777777", "abc"]),
        (
            iban,
            ["GB82WEST12345698765432", "DE89 3704 0044 0532 0130 00"],
            ["GB82WEST12345698765433", "12"],
        ),
    ],
)
def test_check_digit_validators(check: Any, good: list[str], bad: list[str]) -> None:
    assert all(check(v) for v in good) and not any(check(v) for v in bad)


def kind(values: list[str]) -> str | None:
    found = class_of_values(values)
    return None if found is None else found[0]


def test_values_are_matched_to_a_class_only_when_most_of_them_fit() -> None:
    emails = ["a@x.test", "b@y.test", "c@z.test", "d@w.test"]
    assert class_of_values(emails) == ("email", 4, 4)
    assert class_of_values([*emails, "not an email"]) == ("email", 4, 5)  # 80% is enough
    assert class_of_values([*emails[:2], "x", "y"]) is None  # half is not
    assert class_of_values(emails[:2]) is None  # too few values say nothing
    assert class_of_values(["", "  ", *emails[:2]]) is None  # blanks do not count
    assert kind(["XAXX010101000", "HEGG560427MVZRRL04", "123-45-6789"]) == "national_id"
    assert kind(["4111111111111111", "5500005555555559", "4111 1111 1111 1111"]) == "card_number"
    assert kind(["002010077777777771"] * 3) == "bank_account"
    assert class_of_values(["plain text", "more text", "even more"]) is None


@pytest.mark.parametrize(
    ("column", "expected"),
    [
        ("tarjeta", "card_number"),
        ("numero_cuenta", "bank_account"),
        ("pasaporte", "national_id"),
        ("imss", "national_id"),
        ("correo_electronico", "email"),
        ("celular", "phone"),
        ("contraseña", "credential"),
        ("tipo_tarjeta", None),
        ("estado_tarjeta", None),
        ("correo_verificado", None),
        ("fecha_curp", None),
    ],
)
def test_spanish_and_mexican_names(column: str, expected: str | None) -> None:
    assert class_of_name(column) == expected


# --- classify --sample: off by default, bounded, read-only, never printed -----------------

SECRETS = ["ana@acme.test", "luis@acme.test", "4111111111111111", "002010077777777771"]


@pytest.fixture
def sampled_db(tmp_path: Path) -> str:
    path = tmp_path / "s.db"
    with sqlite3.connect(path) as conn:
        conn.executescript(
            "CREATE TABLE customers (id INT, contact TEXT, notes TEXT, tarjeta TEXT, cta TEXT);"
            "INSERT INTO customers VALUES "
            "(1, 'ana@acme.test', 'hola', '4111111111111111', '002010077777777771'),"
            "(2, 'luis@acme.test', 'x', '5500005555555559', '002010077777777771'),"
            "(3, 'eva@acme.test', 'y', '4111 1111 1111 1111', '002010077777777771');"
            "CREATE TABLE network_docs (rfc_number INT);"
            "INSERT INTO network_docs VALUES (7230), (2616), (3986);"
        )
    conn.close()
    return f"sqlite:///{path}"


class Statements:
    """Every statement the engines run, with parameters, while the block is active."""

    def __enter__(self) -> list[tuple[str, Any]]:
        import sqlalchemy as sa  # noqa: PLC0415

        self.sa = sa
        self.seen: list[tuple[str, Any]] = []

        def hook(_conn: Any, _cursor: Any, statement: str, parameters: Any, *_rest: Any) -> None:
            self.seen.append((statement, parameters))

        self.hook = hook
        sa.event.listen(sa.engine.Engine, "before_cursor_execute", hook)
        return self.seen

    def __exit__(self, *_exc: object) -> None:
        self.sa.event.remove(self.sa.engine.Engine, "before_cursor_execute", self.hook)


def reads_data(statements: list[tuple[str, Any]]) -> list[str]:
    return [s for s, _ in statements if "FROM customers" in s or "FROM network_docs" in s]


def test_sampling_is_off_by_default_and_no_row_is_read(sampled_db: str) -> None:
    with Statements() as seen:
        code, out, _err = run_cli("classify", "--db", sampled_db)
    assert code == 0 and reads_data(seen) == []
    assert "NAMES only" in out and "customers.contact" not in out  # only a sample finds it


def test_sampling_finds_columns_by_value_and_confirms_by_name(sampled_db: str) -> None:
    code, out, err = run_cli("classify", "--db", sampled_db, "--sample", "50")
    assert code == 0, err
    assert "customers.contact: email  # values only (3 of 3 sampled)" in out
    assert "customers.tarjeta: card_number  # name and values (3 of 3 sampled)" in out
    assert "customers.cta: bank_account  # values only (3 of 3 sampled)" in out
    assert "network_docs.rfc_number: national_id  # name only (values did not confirm it)" in out
    assert "customers.notes" not in out and "bounded sample" in out


def test_sampled_values_are_never_printed(sampled_db: str) -> None:
    for fmt in ("yaml", "json"):
        _code, out, err = run_cli("classify", "--db", sampled_db, "--sample", "50", "--format", fmt)
        for secret in SECRETS:
            assert secret not in out and secret not in err, (fmt, secret)


def test_sampling_is_bounded_read_only_and_one_select_per_column(sampled_db: str) -> None:
    with Statements() as seen:
        code, _out, err = run_cli("classify", "--db", sampled_db, "--sample", "1000")
    assert code == 0, err
    selects = [(s, p) for s, p in seen if "FROM customers" in s]
    assert len(selects) == 5  # one per column of customers, nothing more
    assert all("LIMIT" in s and "IS NOT NULL" in s for s, _ in selects)
    assert all(MAX_SAMPLE in tuple(p) for _, p in selects)
    order = [s for s, _ in seen]
    assert order.index("PRAGMA query_only = ON") < order.index(selects[0][0])


def test_the_sampler_clips_a_size_above_the_maximum_even_when_called_directly(
    sampled_db: str,
) -> None:
    from sqlguardllm.classes import sample_values  # noqa: PLC0415

    with Statements() as seen:
        sample_values(sampled_db, {"customers": ("contact",)}, set(), 5000)
    (select,) = [(s, p) for s, p in seen if "FROM customers" in s]
    assert MAX_SAMPLE in tuple(select[1]) and 5000 not in tuple(select[1])


def test_the_sampling_transaction_cannot_write(tmp_path: Path) -> None:
    import sqlalchemy as sa  # noqa: PLC0415

    engine = sa.create_engine(f"sqlite:///{tmp_path / 'w.db'}")
    with engine.connect() as conn:
        conn.execute(sa.text("CREATE TABLE t (a INT)"))
        conn.commit()
        _read_only(conn, sa.text)
        with pytest.raises(sa.exc.OperationalError, match="readonly"):
            conn.execute(sa.text("INSERT INTO t VALUES (1)"))
    engine.dispose()


def test_sampling_skips_what_the_policy_already_decides(sampled_db: str, tmp_path: Path) -> None:
    policy = tmp_path / "p.json"
    policy.write_text(
        json.dumps(
            {
                "dialect": "sqlite",
                "tables": ["customers", "network_docs"],
                "hidden_columns": ["customers.contact"],
                "not_sensitive": {"network_docs.rfc_number": "IETF RFC number"},
            }
        )
    )
    with Statements() as seen:
        _code, out, _err = run_cli(
            "classify", "--db", sampled_db, "--sample", "9", "--policy", str(policy)
        )
    assert "contact" not in out and "rfc_number" not in out
    joined = " ".join(s for s, _ in seen)
    assert "customers.contact" not in joined and "contact" not in " ".join(
        s for s, _ in seen if "SELECT CAST" in s
    )


@pytest.mark.parametrize("bad", ["-1", "1001", "0x"])
def test_sample_must_be_a_sensible_number(sampled_db: str, bad: str) -> None:
    code, _out, err = run_cli("classify", "--db", sampled_db, "--sample", bad)
    assert code == 2 and "Traceback" not in err


def test_the_sampled_patch_is_still_a_valid_policy(sampled_db: str) -> None:
    yaml = pytest.importorskip("yaml")
    _code, out, _err = run_cli("classify", "--db", sampled_db, "--sample", "50")
    policy = Policy.from_dict({"dialect": "sqlite", "tables": ["customers"], **yaml.safe_load(out)})
    assert effective_columns(policy)[1]["customers.contact"] == "partial"


# --- per-role overrides in a policy set ---------------------------------------------------


def role_guards() -> dict[str, Guard]:
    from sqlguardllm import PolicySet  # noqa: PLC0415

    base = {
        "dialect": "postgres",
        "tables": ["customers"],
        "schema": {"customers": ["id", "name", "email", "rfc"]},
        "data_classes": {
            "email": {"action": "mask", "strategy": "partial"},
            "national_id": {"action": "hide"},
        },
        "column_classes": {"customers.email": "email", "customers.rfc": "national_id"},
    }
    roles = {
        "analyst": {},
        "support": {"add": {"data_classes": {"email": {"action": "hide"}}}},
        "auditor": {
            "data_classes": {
                "email": {"action": "mask", "strategy": "hash"},
                "national_id": {"action": "mask", "strategy": "partial"},
            }
        },
        "careless": {"column_classes": {"customers.email": "email"}},
    }
    policies = PolicySet.from_dict({"base": base, "roles": roles})
    return {role: policies.guard(role) for role in policies.roles}


def test_a_role_can_change_what_a_class_does() -> None:
    guards = role_guards()
    assert guards["analyst"].check("SELECT email FROM customers").ok
    assert not guards["analyst"].check("SELECT rfc FROM customers").ok
    assert not guards["support"].check("SELECT email FROM customers").ok  # hidden for support
    hashed = guards["auditor"].check("SELECT email FROM customers")
    assert hashed.ok and hashed.sql is not None and "SHA256" in hashed.sql
    assert guards["auditor"].check("SELECT rfc FROM customers").ok  # masked, not hidden


def test_replacing_column_classes_in_a_role_drops_the_inherited_protection() -> None:
    """A role key replaces the inherited value; use `add` to extend. The docs warn about it."""
    careless = role_guards()["careless"]
    assert careless.check("SELECT rfc FROM customers").ok  # rfc is no longer classified here


# --- classify on the demo database (#294) -------------------------------------------------


def test_classify_on_the_demo_database_proposes_what_the_demo_policy_hides(tmp_path: Path) -> None:
    from sqlguardllm.demo import DEMO_POLICY, build_demo_database  # noqa: PLC0415

    url = build_demo_database(tmp_path)
    code, out, err = run_cli("classify", "--db", url, "--format", "json")
    assert code == 0, err
    patch = json.loads(out)
    assert patch["column_classes"] == {"customers.email": "email"}
    assert patch["evidence"] == {"customers.email": "name only"}
    assert DEMO_POLICY["hidden_columns"] == ["customers.email"]  # the demo already protects it

    code, out, err = run_cli("classify", "--db", url, "--format", "json", "--sample", "100")
    assert code == 0, err
    sampled = json.loads(out)
    assert sampled["column_classes"] == {"customers.email": "email"}
    assert sampled["evidence"]["customers.email"].startswith("name and values")
