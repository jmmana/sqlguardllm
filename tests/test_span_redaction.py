"""Experimental span redaction (#374): detectors, overlaps, result delivery and fail-closed SQL."""

from __future__ import annotations

import time
from typing import Any

import pytest

from sqlguardllm import Guard, Policy
from sqlguardllm.result_delivery import DeliveryDenied, Field, ResultPolicy
from sqlguardllm.span_redaction import redact_spans


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("mail ana.lopez+x@example.co.uk now", "mail <EMAIL> now"),
        ("correo josé@ejemplo.mx ok", "correo <EMAIL> ok"),
        ("card 4111 1111 1111 1111.", "card <CARD>."),
        ("card 4111-1111-1111-1111", "card <CARD>"),
        ("ssn 123-45-6789 end", "ssn <NATIONAL_ID> end"),
        ("call +1 (555) 123-4567 now", "call <PHONE> now"),
        ("call 555-123-4567", "call <PHONE>"),
        ("call +525512345678", "call <PHONE>"),
        ("iban GB82 WEST 1234 5698 7654 32 ok", "iban <IBAN> ok"),
        ("iban DE89370400440532013000", "iban <IBAN>"),
        ("from 192.168.1.20 and 10.0.0.1", "from <IP> and <IP>"),
    ],
)
def test_true_positives(text: str, expected: str) -> None:
    assert redact_spans(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "card 4111111111111112",  # fails Luhn
        "order 1234567890123",  # 13 digits, fails Luhn
        "ssn 000-12-3456",
        "ssn 666-12-3456",
        "ssn 900-12-3456",
        "ssn 123-00-6789",
        "ssn 123-45-0000",
        "date 2024-01-15 at 10:30",
        "iban GB82WEST12345698765433",  # bad checksum
        "ip 999.1.1.1 and 1.2.3 and 1.2.3.4.5",
        "mail user@localhost and @handle and a@b",
        "total 12345 items, version 3.4",
        "no personal data here",
        "",
    ],
)
def test_near_misses_are_untouched(text: str) -> None:
    assert redact_spans(text) == text


def test_overlaps_merge_and_the_higher_priority_label_wins() -> None:
    # The card also looks like a phone number: one placeholder, no leftover digits.
    assert redact_spans("pay 4111 1111 1111 1111 today") == "pay <CARD> today"
    # Two touching extra spans merge into one, with the earlier detector's label.
    out = redact_spans("abcdefghij", [lambda t: [(0, 6, "AAA"), (4, 10, "BBB")]])
    assert out == "<AAA>"


def test_deterministic_unicode_and_no_leak_in_placeholders() -> None:
    text = "héllo 😀 ana@example.com ñandú 123-45-6789 日本語"
    out = redact_spans(text)
    assert out == "héllo 😀 <EMAIL> ñandú <NATIONAL_ID> 日本語"
    assert out == redact_spans(text)
    for secret in ("ana", "example", "123", "6789"):
        assert secret not in out


def test_extra_detectors_and_invalid_spans() -> None:
    def names(text: str) -> list[tuple[int, int, str]]:
        i = text.find("Marta")
        return [(i, i + 5, "PERSON")] if i >= 0 else []

    assert redact_spans("hi Marta, x@y.org", [names]) == "hi <PERSON>, <EMAIL>"
    for bad in ([(0, 0, "X")], [(0, 99, "X")], [(0, 1, "bad label")], [(-1, 2, "X")]):
        with pytest.raises(ValueError):
            redact_spans("abc", [lambda _t, bad=bad: bad])


def _policy(**kwargs: object) -> ResultPolicy:
    return ResultPolicy({"t.body": "redact_spans", "t.id": "plain"}, **kwargs)  # type: ignore[arg-type]


def test_result_policy_redacts_spans_only_in_text() -> None:
    policy = _policy()
    fields = [Field("id", "t.id"), Field("body", "t.body")]
    rows = [[1, "mail a@b.com"], [2, None], [3, "clean"]]
    assert policy.protect(fields, ["id", "body"], rows) == [
        [1, "mail <EMAIL>"],
        [2, None],
        [3, "clean"],
    ]
    numeric = ResultPolicy({"t.n": "redact_spans"})
    assert numeric.protect([Field("n", "t.n")], ["n"], [[4111111111111111], [1.5]]) == [
        [4111111111111111],
        [1.5],
    ]


def test_result_policy_refuses_unsupported_values_and_faulty_detectors() -> None:
    policy = ResultPolicy({"t.body": "redact_spans"})
    with pytest.raises(DeliveryDenied):
        policy.protect([Field("body", "t.body")], ["body"], [[b"a@b.com"]])

    def boom(_text: str) -> list[tuple[int, int, str]]:
        raise RuntimeError("secret a@b.com")

    faulty = ResultPolicy({"t.body": "redact_spans"}, detectors=[boom])
    with pytest.raises(DeliveryDenied):
        faulty.protect([Field("body", "t.body")], ["body"], [["a@b.com"]])
    with pytest.raises(DeliveryDenied) as info:
        ResultPolicy({"t.body": "redact_spans"}, detectors=[lambda t: [(0, 99, "X")]]).protect(
            [Field("body", "t.body")], ["body"], [["a@b.com"]]
        )
    assert "a@b.com" not in str(info.value)


@pytest.mark.parametrize("applied", ["null", "redact", "redact_spans"])
def test_result_policy_keeps_values_the_database_already_masked(applied: str) -> None:
    policy = ResultPolicy({"t.body": "redact_spans"})
    out = policy.protect([Field("body", "t.body", applied)], ["body"], [["***"], [None]])
    assert out in ([["***"], [None]],)


@pytest.mark.parametrize("applied", ["hash", "partial"])
def test_result_policy_refuses_weaker_prior_masks(applied: str) -> None:
    policy = ResultPolicy({"t.body": "redact_spans"})
    with pytest.raises(DeliveryDenied):
        policy.protect([Field("body", "t.body", applied)], ["body"], [["x"]])


def test_option_off_changes_nothing() -> None:
    policy = ResultPolicy({"t.body": "partial", "t.id": "plain"})
    rows = policy.protect(
        [Field("id", "t.id"), Field("body", "t.body")], ["id", "body"], [[1, "a@b.com"]]
    )
    assert rows == [[1, "a@***"[:2] + "***"]]


@pytest.mark.parametrize("dialect", ["sqlite", "postgres", "mysql", "tsql"])
def test_sql_paths_fail_closed_to_the_whole_value_mask(dialect: str) -> None:
    kwargs: dict[str, Any] = {
        "dialect": dialect,
        "tables": ["tickets"],
        "masked_columns": {"tickets.body": "redact_spans"},
        "schema": {"tickets": ["id", "body"]},
    }
    guard = Guard(Policy(**kwargs))
    for sql in (
        "SELECT body FROM tickets",
        "SELECT * FROM tickets",
        "SELECT UPPER(body) FROM tickets",
    ):
        result = guard.check(sql)
        assert result.ok and result.sql is not None
        assert "'***'" in result.sql
        redacted = Guard(Policy(**{**kwargs, "masked_columns": {"tickets.body": "redact"}}))
        assert redacted.check(sql).sql == result.sql
    explained = guard.explain("SELECT body FROM tickets")
    assert explained.masked_columns == {"tickets.body": "redact_spans"}


def test_masked_span_column_still_cannot_be_filtered() -> None:
    guard = Guard(
        Policy(
            dialect="sqlite", tables=["tickets"], masked_columns={"tickets.body": "redact_spans"}
        )
    )
    assert not guard.check("SELECT id FROM tickets WHERE body LIKE '%a@b.com%'").ok


def test_data_class_accepts_the_strategy() -> None:
    policy = Policy(
        dialect="sqlite",
        tables=["tickets"],
        data_classes={"notes": {"action": "mask", "strategy": "redact_spans"}},
        column_classes={"tickets.body": "notes"},
    )
    result = Guard(policy).check("SELECT body FROM tickets")
    assert result.ok and result.sql is not None and "***" in result.sql


_MIXED = "Contact ana@example.com or +1 415 555 2671, card 4111 1111 1111 1111, ip 10.0.0.1. "
_ADVERSARIAL = {
    "letters": "a" * 100_000,
    "digits": "1" * 100_000,
    "digit_space": "1 " * 50_000,
    "digit_dot": "1." * 50_000,
    "label_dot": "a." * 50_000,
    "email_domain": "x@" + "a." * 50_000,
    "iban_groups": "AB12 " + "ABCD " * 20_000,
    "plus_one": "+1" * 50_000,
    "digit_dash": "1-" * 50_000,
    "mixed": (_MIXED * 2000)[:100_000],
}


@pytest.mark.parametrize("name", sorted(_ADVERSARIAL))
def test_redact_spans_is_linear_on_adversarial_input(name: str) -> None:
    text = _ADVERSARIAL[name]
    start = time.perf_counter()
    redact_spans(text)
    assert time.perf_counter() - start < 2.0


@pytest.mark.parametrize(
    "text",
    [
        "",
        "plain text",
        "mail ana@example.com now",
        "card 4111 1111 1111 1111 and ssn 123-45-6789",
        "call +1 415 555 2671 or 415-555-2671",
        "iban GB82 WEST 1234 5698 7654 32 ip 192.168.1.1",
        "<EMAIL> <CARD> already redacted",
        _MIXED,
    ],
)
def test_redact_spans_is_idempotent(text: str) -> None:
    once = redact_spans(text)
    assert redact_spans(once) == once


@pytest.mark.parametrize("padding", ["z" * 70, "9" * 80, "z" * 200, "a1" * 40])
def test_email_glued_to_long_run_is_redacted(padding: str) -> None:
    out = redact_spans(f"ref:{padding}jane.doe@example.com end")
    assert "<EMAIL>" in out
    assert "example.com" not in out
    assert "@" not in out
    assert out.endswith(" end")
