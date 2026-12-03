"""Query advice (#291): findings, the score and the rules around them."""

from __future__ import annotations

import json
from typing import Any

import pytest

from sqlguardllm import Guard, Policy, PolicyError, ViolationCode
from sqlguardllm.advice import DEFAULT_WEIGHTS, FINDING_CODES
from sqlguardllm.schema import policy_schema

DIALECTS = ("postgres", "mysql", "tsql", "sqlite", "snowflake", "bigquery")
TABLES = ["ventas", "orders", "customers", "countries"]


def guard(dialect: str = "postgres", **advice: Any) -> Guard:
    return Guard(Policy(dialect=dialect, tables=TABLES, advice=advice))


def codes(sql: str, dialect: str = "postgres", **advice: Any) -> list[str]:
    result = guard(dialect, **advice).explain(sql).advice
    assert result is not None
    return [f.code for f in result.findings]


# --- each finding fires, and stays quiet when it should ----------------------------------


@pytest.mark.parametrize("dialect", DIALECTS)
def test_select_star_and_no_filter(dialect: str) -> None:
    found = codes("SELECT * FROM ventas", dialect)
    assert {"select-star", "no-filter", "no-row-bound"} <= set(found)


@pytest.mark.parametrize("dialect", DIALECTS)
def test_a_bounded_filtered_query_with_columns_is_clean(dialect: str) -> None:
    limit = "TOP 10 " if dialect == "tsql" else ""
    tail = "" if dialect == "tsql" else " LIMIT 10"
    sql = f"SELECT {limit}id, total FROM ventas WHERE id = 7{tail}"
    advice = guard(dialect).explain(sql).advice
    assert advice is not None and advice.findings == () and advice.score == 100


def test_qualified_star_and_count_star() -> None:
    assert "select-star" in codes("SELECT o.* FROM orders o WHERE o.id = 1 LIMIT 5")
    assert "select-star" not in codes("SELECT COUNT(*) FROM orders WHERE id > 1")


def test_a_filtered_aggregate_needs_no_row_bound() -> None:
    assert codes("SELECT COUNT(*) FROM orders WHERE id > 1") == []
    assert "no-row-bound" in codes("SELECT id FROM orders WHERE id > 1")


def test_no_filter_skips_small_tables_and_selects_with_a_where() -> None:
    assert "no-filter" in codes("SELECT code FROM countries LIMIT 5")
    assert "no-filter" not in codes(
        "SELECT code FROM countries LIMIT 5", small_tables=["countries"]
    )
    assert "no-filter" not in codes("SELECT code FROM countries WHERE code = 'CO' LIMIT 5")


@pytest.mark.parametrize("dialect", DIALECTS)
def test_leading_wildcard(dialect: str) -> None:
    assert "leading-wildcard" in codes(
        "SELECT id FROM orders WHERE name LIKE '%x' LIMIT 5", dialect
    )
    assert "leading-wildcard" not in codes(
        "SELECT id FROM orders WHERE name LIKE 'x%' LIMIT 5", dialect
    )


def test_function_on_a_filtered_column() -> None:
    assert "function-on-filtered-column" in codes(
        "SELECT id FROM orders WHERE UPPER(email) = 'A' LIMIT 5"
    )
    assert "function-on-filtered-column" in codes(
        "SELECT id FROM orders WHERE CAST(total AS TEXT) = '5' LIMIT 5"
    )
    assert "function-on-filtered-column" not in codes(
        "SELECT UPPER(email) FROM orders WHERE id = 5 LIMIT 5"
    )  # a function in the projection is fine
    assert "function-on-filtered-column" not in codes(
        "SELECT id FROM orders WHERE id = 5 AND total > 1 OR id = 6 LIMIT 5"
    )  # AND and OR are not functions


def test_or_chain_needs_several_columns() -> None:
    wide = "SELECT id FROM orders WHERE a=1 OR b=2 OR c=3 OR d=4 LIMIT 5"
    same = "SELECT id FROM orders WHERE a=1 OR a=2 OR a=3 OR a=4 LIMIT 5"
    assert "or-chain" in codes(wide)
    assert "or-chain" not in codes(same)
    assert "or-chain" not in codes("SELECT id FROM orders WHERE a=1 OR b=2 LIMIT 5")


def test_unlinked_join_and_deep_nesting() -> None:
    cross = "SELECT o.id FROM orders o CROSS JOIN customers c WHERE o.id > 1 LIMIT 5"
    linked = (
        "SELECT o.id FROM orders o JOIN customers c ON c.id = o.customer_id WHERE o.id>1 LIMIT 5"
    )
    assert "unlinked-join" in codes(cross)
    assert "unlinked-join" not in codes(linked)
    deep = (
        "SELECT id FROM (SELECT id FROM (SELECT id FROM (SELECT id FROM orders WHERE id > 1)"
        " a WHERE id > 2) b WHERE id > 3) c WHERE id > 4 LIMIT 5"
    )
    assert "deep-nesting" in codes(deep)


def test_order_by_without_a_bound() -> None:
    assert "order-without-limit" in codes("SELECT id FROM orders WHERE id > 1 ORDER BY id")
    assert "order-without-limit" not in codes(
        "SELECT id FROM orders WHERE id > 1 ORDER BY id LIMIT 3"
    )


# --- the score ---------------------------------------------------------------------------


def test_the_wasteful_query_scores_below_the_clean_one() -> None:
    g = guard()
    bad = g.explain("SELECT * FROM ventas").advice
    good = g.explain("SELECT id, total FROM ventas WHERE fecha >= '2026-01-01' LIMIT 100").advice
    assert bad is not None and good is not None
    assert bad.score < good.score == 100
    assert bad.score == 100 - sum(f.penalty for f in bad.findings)


def test_the_score_never_drops_below_one_and_repeats_are_capped() -> None:
    advice = guard(weights={"select-star": 100}).explain("SELECT * FROM ventas").advice
    assert advice is not None and advice.score == 1
    many = " UNION ALL ".join(["SELECT * FROM ventas"] * 6)
    capped = guard().explain(many).advice
    assert capped is not None
    stars = [f for f in capped.findings if f.code == "select-star"]
    assert len(stars) == 6 and sum(f.penalty for f in stars) == 2 * DEFAULT_WEIGHTS["select-star"]


def test_weights_and_warn_below() -> None:
    advice = (
        guard(weights={"select-star": 0, "no-filter": 0, "no-row-bound": 0})
        .explain("SELECT * FROM ventas")
        .advice
    )
    assert advice is not None and advice.score == 100 and not advice.warn
    flagged = guard(warn_below=60).explain("SELECT * FROM ventas").advice
    assert flagged is not None and flagged.warn is True


def test_columns_are_reported_by_clause_as_written() -> None:
    sql = (
        "SELECT o.id, UPPER(c.name) FROM orders o JOIN customers c ON c.id = o.customer_id "
        "WHERE o.total > 5 GROUP BY o.id, c.name ORDER BY o.id LIMIT 5"
    )
    advice = guard().explain(sql).advice
    assert advice is not None
    assert advice.columns["projected"] == ("c.name", "o.id")
    assert advice.columns["filtered"] == ("o.total",)
    assert advice.columns["joined"] == ("c.id", "o.customer_id")
    assert advice.columns["grouped"] == ("c.name", "o.id")
    assert advice.columns["ordered"] == ("o.id",)
    assert advice.columns["in_functions"] == ("c.name",)


# --- the decision ------------------------------------------------------------------------


def test_advice_never_changes_the_decision_without_min_score() -> None:
    plain = Guard(Policy(dialect="postgres", tables=TABLES))
    advised = guard(warn_below=90)
    for sql in ("SELECT * FROM ventas", "SELECT 1", "DROP TABLE ventas"):
        a, b = plain.check(sql), advised.check(sql)
        assert (a.ok, a.sql, a.codes) == (b.ok, b.sql, b.codes)


def test_min_score_rejects_with_an_experimental_code() -> None:
    g = guard(min_score=80)
    refused = g.check("SELECT * FROM ventas")
    assert not refused.ok and ViolationCode.LOW_QUERY_SCORE in refused.codes
    assert refused.violations[0].fix and "score 50" in refused.violations[0].detail
    assert g.check("SELECT id FROM ventas WHERE id = 1 LIMIT 5").ok
    assert Guard(Policy(dialect="postgres", tables=TABLES, advice={"min_score": 80}), language="es")


def test_advice_is_off_by_default_and_when_disabled() -> None:
    off = Guard(Policy(dialect="postgres", tables=TABLES))
    assert off.explain("SELECT * FROM ventas").advice is None
    assert "advice" not in off.explain("SELECT * FROM ventas").to_dict()
    disabled = Guard(Policy(dialect="postgres", tables=TABLES, advice={"enabled": False}))
    assert disabled.explain("SELECT * FROM ventas").advice is None


def test_a_procedure_or_a_rejected_parse_has_no_advice() -> None:
    assert guard().explain("not sql at all ((").advice is None


def test_advice_never_contains_context_values() -> None:
    policy = Policy(
        dialect="postgres",
        tables=TABLES,
        row_filters={"orders": "customer_id = {user.id}"},
        advice={},
    )
    explanation = Guard(policy).explain(
        "SELECT * FROM orders", {"user": {"id": "tenant-secret-42"}}
    )
    assert explanation.advice is not None
    assert "tenant-secret-42" not in json.dumps(explanation.advice.to_dict())


def test_explain_to_dict_carries_the_advice() -> None:
    data = guard().explain("SELECT * FROM ventas").to_dict()
    assert data["advice"]["score"] == 50
    assert {f["code"] for f in data["advice"]["findings"]} <= set(FINDING_CODES)


# --- configuration -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad",
    [
        {"nope": 1},
        {"enabled": "yes"},
        {"small_tables": "orders"},
        {"small_tables": [1]},
        {"weights": {"made-up": 5}},
        {"weights": {"select-star": 101}},
        {"weights": {"select-star": True}},
        {"warn_below": 0},
        {"min_score": 101},
        {"min_score": True},
        "advice",
    ],
)
def test_a_bad_advice_section_is_a_policy_error(bad: Any) -> None:
    with pytest.raises(PolicyError):
        Policy(dialect="postgres", tables=TABLES, advice=bad)


def test_the_policy_schema_describes_advice() -> None:
    advice = policy_schema()["properties"]["advice"]
    assert set(advice["properties"]) == {
        "enabled",
        "small_tables",
        "weights",
        "warn_below",
        "min_score",
    }
    assert advice["properties"]["weights"]["propertyNames"]["enum"] == list(FINDING_CODES)


def test_policy_files_accept_advice(tmp_path: Any) -> None:
    path = tmp_path / "p.yaml"
    path.write_text("dialect: postgres\ntables: [ventas]\nadvice:\n  warn_below: 60\n")
    policy = Policy.from_file(path)
    assert policy.advice == {"warn_below": 60}
    assert Guard(policy).explain("SELECT * FROM ventas").advice is not None


# --- per-table breakdown (#291) ----------------------------------------------------------

TABLE_SCHEMA = {
    "orders": ["id", "total", "customer_id", "created_at"],
    "customers": ["id", "name", "email"],
}


def per_table(sql: str, **advice: Any) -> dict[str, Any]:
    policy = Policy(
        dialect="postgres", tables=list(TABLE_SCHEMA), schema=TABLE_SCHEMA, advice=advice
    )
    result = Guard(policy).explain(sql).advice
    assert result is not None
    return {t: dict(c) for t, c in result.tables.items()}


def test_aliases_and_unqualified_columns_resolve_to_their_tables() -> None:
    sql = (
        "SELECT o.id, UPPER(c.name), total FROM orders o JOIN customers c ON c.id = o.customer_id "
        "WHERE o.created_at >= '2026-01-01' AND LOWER(c.email) = 'a' "
        "GROUP BY o.id, c.name, total ORDER BY o.id LIMIT 5"
    )
    tables = per_table(sql)
    assert tables["orders"] == {
        "filtered": ("created_at",),
        "grouped": ("id", "total"),
        "joined": ("customer_id",),
        "ordered": ("id",),
        "projected": ("id", "total"),
    }
    assert tables["customers"] == {
        "filtered": ("email",),
        "grouped": ("name",),
        "in_functions": ("email", "name"),
        "joined": ("id",),
        "projected": ("name",),
    }


def test_subquery_columns_belong_to_the_physical_table() -> None:
    tables = per_table(
        "SELECT id FROM (SELECT id, total FROM orders WHERE total > 5) t WHERE id > 1"
    )
    assert tables == {"orders": {"filtered": ("total",), "projected": ("id", "total")}}


def test_stars_and_correlated_subqueries() -> None:
    tables = per_table(
        "SELECT * FROM orders o WHERE EXISTS "
        "(SELECT 1 FROM customers c WHERE c.id = o.customer_id) LIMIT 3"
    )
    assert tables["orders"] == {"filtered": ("customer_id",), "projected": ("*",)}
    assert tables["customers"] == {"filtered": ("id",)}


def test_an_unqualified_column_with_no_single_owner_is_left_out() -> None:
    policy = Policy(
        dialect="postgres",
        tables=list(TABLE_SCHEMA),
        advice={},  # no schema: an unqualified `id` over two tables belongs to neither
    )
    result = Guard(policy).explain("SELECT id FROM orders o JOIN customers c ON c.id = o.id").advice
    assert result is not None and "projected" not in result.tables.get("orders", {})


def test_the_breakdown_is_in_the_serialized_advice() -> None:
    data = guard().explain("SELECT id FROM orders WHERE total > 1 LIMIT 5").to_dict()["advice"]
    assert data["tables"] == {"orders": {"filtered": ["total"], "projected": ["id"]}}
