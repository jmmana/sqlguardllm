"""Verified queries on a real PostgreSQL (#287): the examples, their expected business results,
tenant isolation, masks, the row limit, the audit trail, and a changed metric being caught."""

from __future__ import annotations

import dataclasses
import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import uuid4

import anyio
import pytest
from mcp import Client

from sqlguardllm import PolicySet
from sqlguardllm.catalog import Catalog
from sqlguardllm.mcp_server import create_server

sa = pytest.importorskip("sqlalchemy")
EXAMPLES = Path(__file__).parents[2] / "examples" / "catalog"
EXPECTED = json.loads((EXAMPLES / "expected.json").read_text(encoding="utf-8"))["cases"]
POLICIES = PolicySet.from_file(EXAMPLES / "policy.yaml")
CONTEXT = json.loads((EXAMPLES / "context.json").read_text(encoding="utf-8"))


@pytest.fixture
def url() -> Iterator[str]:
    base = os.environ.get("SQLGUARD_PG_URL")
    if not base:
        if os.environ.get("SQLGUARD_REQUIRE_ENGINES") == "1":
            pytest.fail("PostgreSQL: SQLGUARD_PG_URL not set")
        pytest.skip("PostgreSQL: SQLGUARD_PG_URL not set")
    name = f"sg_catalog_{uuid4().hex[:12]}"
    admin = sa.create_engine(base, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.exec_driver_sql(f"CREATE DATABASE {name}")
    target = sa.make_url(base).set(database=name)
    engine = sa.create_engine(target)
    with engine.begin() as conn:
        conn.exec_driver_sql((EXAMPLES / "fixtures.sql").read_text("utf-8"))
    engine.dispose()
    try:
        yield target.render_as_string(hide_password=False)
    finally:
        with admin.connect() as conn:
            conn.exec_driver_sql(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
        admin.dispose()


def server(url: str, role: str, catalog: Any = None, **options: Any) -> Any:
    return create_server(
        POLICIES.for_role(role),
        url,
        context=options.pop("context", CONTEXT),
        role=role,
        catalog=catalog if catalog is not None else EXAMPLES / "catalog.yaml",
        **options,
    )


def call(srv: Any, tool: str, **args: Any) -> Any:
    async def go() -> Any:
        async with Client(srv) as client:
            return await client.call_tool(tool, args)

    return anyio.run(go)


def run(srv: Any, query_id: str, parameters: dict[str, Any]) -> Any:
    return call(srv, "run_verified_query", query_id=query_id, parameters=parameters)


@pytest.mark.parametrize("case", EXPECTED, ids=[f"{c['id']}-{c['role']}" for c in EXPECTED])
def test_the_examples_return_their_expected_business_results(
    url: str, case: dict[str, Any]
) -> None:
    result = run(server(url, case["role"]), case["id"], case["parameters"])
    assert not result.is_error, result.content
    data = result.structured_content
    assert data["columns"] == case["columns"] and data["rows"] == case["rows"]
    assert data["query_id"] == case["id"] and data["catalog_version"] == "2026-12-01"


def test_a_changed_metric_definition_is_caught_by_the_expected_results(url: str) -> None:
    """Gross sales instead of net sales: valid SQL, passes the policy, and the wrong number."""
    definition = json.loads(json.dumps(_as_dict(Catalog.from_file(EXAMPLES / "catalog.yaml"))))
    sales = next(q for q in definition["queries"] if q["id"] == "net_sales_by_month")
    sales["sql"] = sales["sql"].replace("SUM(total - discount)", "SUM(total)")
    changed = Catalog.from_dict(definition)
    case = next(c for c in EXPECTED if c["id"] == "net_sales_by_month" and c["role"] == "analyst")
    got = run(server(url, "analyst", catalog=changed), case["id"], case["parameters"])
    assert not got.is_error  # the policy cannot tell: that is why the expected results exist
    assert got.structured_content["rows"] != case["rows"]
    assert got.structured_content["rows"] == [["2026-01", 300], ["2026-02", 200], ["2026-03", 300]]


def _as_dict(catalog: Catalog) -> dict[str, Any]:
    return {
        "version": catalog.version,
        "dialect": catalog.dialect,
        "queries": [
            {
                "id": q.id,
                "description": q.description,
                "sql": q.sql,
                "roles": list(q.roles),
                "params": {
                    p.name: {"type": p.type, "required": p.required, "description": p.description}
                    for p in q.params
                },
            }
            for q in catalog.queries
        ],
    }


def test_a_role_that_may_not_see_a_query_cannot_discover_or_invoke_it(url: str) -> None:
    analyst = server(url, "analyst")
    listed = call(analyst, "list_verified_queries").structured_content
    assert [q["id"] for q in listed["queries"]] == [
        "net_sales_by_month",
        "top_customers_by_net_sales",
    ]
    hidden = run(analyst, "customer_directory", {"pattern": "%"})
    missing = run(analyst, "no_such_query", {})
    assert hidden.is_error and missing.is_error
    assert str(hidden.content) == str(missing.content)


def test_tenants_receive_only_their_own_rows(url: str) -> None:
    first = run(server(url, "analyst"), "net_sales_by_month", EXPECTED[0]["parameters"])
    other = server(url, "analyst", context={"user": {"tenant": "t2"}})
    second = run(other, "net_sales_by_month", EXPECTED[0]["parameters"])
    assert first.structured_content["rows"] == EXPECTED[0]["rows"]
    assert second.structured_content["rows"] == [["2026-01", 900]]  # Eva's 999 - 99, nobody else's


def test_masks_and_the_row_limit_apply_to_verified_queries(url: str) -> None:
    manager = server(url, "manager")
    directory = run(manager, "customer_directory", {"pattern": "%"}).structured_content
    assert directory["rows"] == [["Ana", "an***"], ["Luis", "lu***"]]
    assert "acme.test" not in json.dumps(directory)
    capped = create_server(
        dataclasses.replace(POLICIES.for_role("manager"), max_rows=1),
        url,
        context=CONTEXT,
        role="manager",
        catalog=EXAMPLES / "catalog.yaml",
    )
    cut = run(capped, "customer_directory", {"pattern": "%"}).structured_content
    assert cut["row_count"] == 1 and cut["truncated"] is True


def test_audit_events_hold_the_id_and_version_and_no_value_or_row(url: str) -> None:
    events: list[Any] = []
    srv = server(url, "manager", audit=events.append)
    run(srv, "customer_directory", {"pattern": "A%"})
    run(srv, "net_sales_by_month", EXPECTED[0]["parameters"])
    assert [(e.catalog_query, e.catalog_version) for e in events] == [
        ("customer_directory", "2026-12-01"),
        ("net_sales_by_month", "2026-12-01"),
    ]
    dump = json.dumps([e.to_dict() for e in events])
    assert "A%" not in dump and "Ana" not in dump and "2026-01-01" not in dump
    assert all(e.allowed for e in events)


def test_invalid_parameters_never_reach_the_database(url: str) -> None:
    srv = server(url, "analyst")
    for params in (
        {},
        {"from_date": "tomorrow", "to_date": "2026-04-01"},
        {"from_date": "2026-01-01", "to_date": "2026-04-01", "x": 1},
    ):
        result = run(srv, "net_sales_by_month", params)
        assert result.is_error and "invalid_parameters" in str(result.content)
