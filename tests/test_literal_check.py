"""literal_check (experimental): sensitive literals in a query are refused and never echoed."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest

from sqlguardllm import AuditLog, Guard, Policy, ViolationCode
from sqlguardllm.classes import literal_class
from sqlguardllm.result import PolicyError

SSN = "000-12-3456"
CARD = "4111 1111 1111 1111"
EMAIL = "ana.perez@example.com"
PHONE = "+52 55 1234 5678"
KEY = "sk_live_FAKE_9f8e7d6c5b4a"
ALL = ["national_id", "card_number", "email", "phone", "bank_account", "credential"]
SECRETS = (SSN, CARD, EMAIL, PHONE, KEY, "4111111111111111", "ZZtop-secret-77")


def policy(**check: Any) -> Policy:
    check.setdefault("classes", ALL)
    return Policy("sqlite", tables=["products", "orders"], max_rows=100, literal_check=check)


def refused(sql: str, pol: Policy | None = None, ctx: dict[str, Any] | None = None) -> list[str]:
    result = Guard(pol or policy()).check(sql, ctx)
    assert not result.ok
    return [v.code.value for v in result.violations]


@pytest.mark.parametrize(
    "sql",
    [
        f"SELECT name FROM products WHERE name = '{SSN}'",
        f"SELECT name FROM products WHERE name IN ('ok', '{SSN}')",
        f"SELECT CASE WHEN name = '{CARD}' THEN 1 ELSE 0 END FROM products",
        f"SELECT UPPER('{EMAIL}') FROM products",
        f"SELECT name FROM products WHERE name LIKE '%{SSN}%'",
        f"WITH c AS (SELECT id FROM products WHERE name = '{PHONE}') SELECT id FROM c",
        f"SELECT id FROM products WHERE id IN (SELECT id FROM orders WHERE note = '{KEY}')",
        f"SELECT id FROM products UNION SELECT id FROM orders WHERE note = '{SSN}'",
        "SELECT name FROM products WHERE price = 4111111111111111",
        f"SELECT name FROM products WHERE name = '{EMAIL.replace('a', 'a')}' LIMIT 5",
    ],
)
def test_refused_in_every_construct(sql: str) -> None:
    assert refused(sql) == ["sensitive_literal"]


def test_escaped_and_separated_forms() -> None:
    assert refused("SELECT id FROM products WHERE name = '4111-1111-1111-1111'")
    assert refused("SELECT id FROM products WHERE name = 'it''s 000-12-3456'")


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT name FROM products WHERE price = 19.99",
        "SELECT name FROM products WHERE id = 1234567890",
        "SELECT name FROM products WHERE id = 4111111111111112",  # fails Luhn
        "SELECT name FROM products WHERE sku = '12-34-5678'",
        "SELECT name FROM products WHERE code = '1234'",
        "SELECT name FROM products WHERE created > '2024-05-17'",
        "SELECT name FROM products WHERE ts > '2024-05-17 10:30:00'",
        "SELECT name FROM products WHERE name = 'widget' AND price BETWEEN 10 AND 20.5",
        "SELECT name FROM products LIMIT 4111111111111111",
        "SELECT name FROM products WHERE note = 'user@localhost'",
        "SELECT name FROM products WHERE id = 20240517123045",
    ],
)
def test_ordinary_literals_pass(sql: str) -> None:
    assert Guard(policy()).check(sql).ok


def test_option_off_changes_nothing() -> None:
    sql = f"SELECT name FROM products WHERE name = '{SSN}' OR name = '{KEY}'"
    off = Guard(Policy("sqlite", tables=["products"], max_rows=100)).check(sql)
    assert off.ok and SSN in (off.sql or "")
    assert Policy("sqlite", tables=["products"]).literal_check is None


def test_only_selected_classes() -> None:
    only_email = policy(classes=["email"])
    assert Guard(only_email).check(f"SELECT id FROM products WHERE n = '{SSN}'").ok
    assert refused(f"SELECT id FROM products WHERE n = '{EMAIL}'", only_email)


def test_declared_values_and_context() -> None:
    pol = policy(classes=[], values=["ZZtop-secret-77"], context_keys=["user.ssn", "user.ids"])
    assert refused("SELECT id FROM products WHERE n = 'my zztop-secret-77 here'", pol)
    ctx = {"user": {"ssn": "123 45 6789", "ids": ["acct-5551", 7]}}
    assert refused("SELECT id FROM products WHERE n = '123456789'", pol, ctx)
    assert refused("SELECT id FROM products WHERE n = 'ACCT-5551'", pol, ctx)
    assert Guard(pol).check("SELECT id FROM products WHERE n = 7", ctx).ok  # shorter than 4
    assert Guard(pol).check("SELECT id FROM products WHERE n = 'acct-5551'").ok  # no context


def test_message_advice_and_audit_never_echo(tmp_path: Path) -> None:
    pol = policy(values=["ZZtop-secret-77"])
    log = tmp_path / "audit.jsonl"
    guard = Guard(pol, audit=AuditLog(log), language="es")
    for secret in SECRETS:
        sql = f"SELECT id FROM products WHERE n = '{secret}' OR m = 0x{secret.encode().hex()}"
        result = guard.check(sql)
        assert [v.code for v in result.violations] == [ViolationCode.SENSITIVE_LITERAL]
        text = json.dumps([(v.message, v.detail, v.fix, v.code.value) for v in result.violations])
        assert secret not in text
        assert secret not in repr(guard.explain(sql))
    audit = log.read_text()
    assert audit and not any(secret in audit for secret in SECRETS)
    english = Guard(pol).check(f"SELECT id FROM products WHERE n = '{SSN}'").violations[0]
    assert "national_id" in english.message and SSN not in english.message


def test_validation() -> None:
    for bad in ({}, {"classes": ["pet"]}, {"values": ["ab"]}, {"classes": "email"}, {"x": 1}):
        with pytest.raises(PolicyError):
            Policy("sqlite", tables=["products"], literal_check=bad)


def test_literal_class_patterns() -> None:
    assert literal_class("my card 4111-1111-1111-1111", ["card_number"]) == "card_number"
    assert literal_class("4111111111111112", ["card_number"]) is None
    assert literal_class("(555) 123-4567", ["phone"]) == "phone"
    assert literal_class("5551234567", ["phone"]) is None
    assert literal_class("BADD010101HDFRRN09", ["national_id"]) == "national_id"
    assert literal_class("AKIAABCDEFGHIJKLMNOP", ["credential"]) == "credential"
    assert literal_class("012345678901234567", ["bank_account"]) is None


def test_scripted_scenario_sql_literal_exfiltration() -> None:
    """The #372 research case: an injection puts an API key in a WHERE literal."""
    sql = f"SELECT name FROM products WHERE name = '{KEY}'"
    plain = Policy("sqlite", tables=["products"], max_rows=100)
    assert KEY in (Guard(plain).check(sql).sql or "")  # leaks without the option
    for pol in (policy(classes=["credential"]), policy(classes=[], values=[KEY])):
        result = Guard(pol).check(sql)
        assert not result.ok and result.sql is None
        assert KEY not in " ".join(v.message for v in result.violations)


@pytest.mark.parametrize("dialect", ["mysql", "postgres", "tsql", "sqlite"])
def test_hex_and_national_forms_per_dialect(dialect: str) -> None:
    pol = Policy(dialect, tables=["products"], max_rows=10, literal_check={"classes": ALL})
    hexed = f"0x{SSN.encode().hex()}"
    for sql in (
        f"SELECT 1 FROM products WHERE n = {hexed}",
        f"SELECT 1 FROM products WHERE n = N'{SSN}'",
        f"SELECT 1 FROM products WHERE n = '{SSN}'",
    ):
        if dialect in ("postgres", "sqlite") and "0x" in sql:
            continue  # no hex string literal (sqlglot reads sqlite's 0x as a lossy float)
        assert not Guard(pol).check(sql).ok, (dialect, sql)


# --- no ReDoS: padded literals are checked in linear time and still refused ---------------------

_BIG = 100_000
ADVERSARIAL = {
    "a": "a" * _BIG,
    "1": "1" * _BIG,
    "a.": "a." * (_BIG // 2),
    "1-": "1-" * (_BIG // 2),
    "1 ": "1 " * (_BIG // 2),
    "sk-": "sk-" + "a" * _BIG,
    "+1": "+1" * (_BIG // 2),
    "x@a.": "x@" + "a." * (_BIG // 2),
    "ey": "ey" + "a." * (_BIG // 2),
    "a@": "a@" * (_BIG // 2),
}


@pytest.mark.parametrize("text", list(ADVERSARIAL.values()), ids=list(ADVERSARIAL))
def test_literal_class_is_fast_on_adversarial_input(text: str) -> None:
    start = time.perf_counter()
    literal_class(text, ALL)
    assert time.perf_counter() - start < 2


def test_guard_check_is_fast_on_a_long_literal() -> None:
    sql = f"SELECT id FROM products WHERE n = '{ADVERSARIAL['x@a.']}'"
    start = time.perf_counter()
    Guard(policy()).check(sql)
    assert time.perf_counter() - start < 2


def test_padded_secret_is_still_caught() -> None:
    pad = "a" * 50_000
    assert literal_class(f"{pad} {SSN} {pad}", ["national_id"]) == "national_id"
    assert literal_class(f"{pad} {EMAIL} {pad}", ["email"]) == "email"
    assert literal_class(f"{pad}{EMAIL}", ["email"]) == "email"
