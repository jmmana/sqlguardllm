"""Verified queries (#287): the catalog format, typed parameters and the MCP tools on SQLite."""

from __future__ import annotations

import io
import json
import re
import sqlite3
from pathlib import Path
from typing import Any

import anyio
import pytest
import yaml
from mcp import Client
from mcp.types import CallToolResult

from sqlguardllm import AuditLog, PolicySet
from sqlguardllm import Policy as GuardPolicy
from sqlguardllm.catalog import (
    Catalog,
    CatalogError,
    check_against_policy,
    placeholder_counts,
    placeholders_of,
    to_bound,
)
from sqlguardllm.cli import main
from sqlguardllm.mcp_server import create_server

EXAMPLES = Path(__file__).parents[1] / "examples" / "catalog"
SECRET = "secret-value-7f3a"


def catalog(
    *queries: dict[str, Any], dialect: str = "sqlite", version: Any = "v1"
) -> dict[str, Any]:
    return {"version": version, "dialect": dialect, "queries": list(queries)}


def query(**changes: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": "sales",
        "description": "Net sales.",
        "sql": "SELECT SUM(total - discount) AS net FROM invoices WHERE issued_at >= :since",
        "params": {"since": {"type": "date"}},
    }
    base.update(changes)
    return {k: v for k, v in base.items() if v is not None}


# --- the format ---------------------------------------------------------------------------


def test_the_example_catalog_loads_and_describes_itself() -> None:
    loaded = Catalog.from_file(EXAMPLES / "catalog.yaml")
    assert loaded.version == "2026-12-01" and loaded.dialect == "postgres"
    assert [q.id for q in loaded.queries] == [
        "net_sales_by_month",
        "top_customers_by_net_sales",
        "customer_directory",
    ]
    sales = loaded.queries[0].describe()
    assert sales["parameters"]["required"] == ["from_date", "to_date"]
    assert sales["parameters"]["properties"]["from_date"]["format"] == "date"
    assert sales["parameters"]["additionalProperties"] is False


def test_roles_decide_what_is_visible() -> None:
    loaded = Catalog.from_file(EXAMPLES / "catalog.yaml")
    assert [q.id for q in loaded.visible_to("analyst")] == [
        "net_sales_by_month",
        "top_customers_by_net_sales",
    ]
    assert len(loaded.visible_to("manager")) == 3
    assert [q.id for q in loaded.visible_to(None)] == ["net_sales_by_month"]


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"queries": [query()]}, "version"),
        ({"version": True, "queries": [query()]}, "version"),
        ({"version": "v", "queries": []}, "non-empty list"),
        ({"version": "v", "queries": [query()], "extra": 1}, "only version"),
        (catalog(query(id="Bad-ID")), "id must be"),
        (catalog(query(id=None)), "id must be"),
        (catalog(query(), query()), "duplicate query id"),
        (catalog(query(sql="")), "sql must be"),
        (catalog(query(description="  ")), "description must be"),
        (catalog(query(roles="analyst")), "roles must be"),
        (catalog(query(extra=1)), "takes only"),
        (catalog(query(sql="SELECT 1; SELECT 2", params={})), "exactly one statement"),
        (catalog(query(sql="SELECT a FROM t WHERE x = ?", params={})), "write parameters as"),
        (
            catalog(query(sql="SELECT a FROM t WHERE x = $1", params={}), dialect="postgres"),
            "write parameters as",
        ),
        (catalog(query(sql="SELECT a FROM t WHERE x = :Upper", params={})), "write parameters as"),
        (catalog(query(params={})), "undeclared parameter"),
        (
            catalog(query(params={"since": {"type": "date"}, "unused": {"type": "string"}})),
            "unused",
        ),
        (catalog(query(params={"since": {"type": "blob"}})), "type must be one of"),
        (catalog(query(params={"since": {"type": "date", "bogus": 1}})), "takes only"),
        (catalog(query(params={"Since": {"type": "date"}})), "invalid parameter name"),
        (catalog(query(params={"since": {"type": "date", "enum": ["nope"]}})), "must be a date"),
        (
            catalog(
                query(
                    sql="SELECT 1 FROM t WHERE n > :n",
                    params={"n": {"type": "integer", "minimum": 5, "maximum": 1}},
                )
            ),
            "minimum is above maximum",
        ),
        (
            catalog(
                query(
                    sql="SELECT 1 FROM t WHERE n > :n",
                    params={"n": {"type": "string", "minimum": 1}},
                )
            ),
            "needs a number",
        ),
        (
            catalog(
                query(
                    sql="SELECT 1 FROM t WHERE n > :n",
                    params={"n": {"type": "integer", "default": "text"}},
                )
            ),
            "must be an integer",
        ),
    ],
)
def test_invalid_catalogs_are_refused_at_load(data: dict[str, Any], message: str) -> None:
    with pytest.raises(CatalogError, match=message):
        Catalog.from_dict(data)


def test_a_missing_or_broken_file_is_a_catalog_error(tmp_path: Path) -> None:
    with pytest.raises(CatalogError, match="cannot read"):
        Catalog.from_file(tmp_path / "nope.yaml")
    bad = tmp_path / "bad.yaml"
    bad.write_text("version: [unterminated")
    with pytest.raises(Exception):  # noqa: B017 - the YAML error, whatever its class
        Catalog.from_file(bad)


# --- typed parameters ---------------------------------------------------------------------


def bound(params: dict[str, Any], given: dict[str, Any] | None, sql: str | None = None) -> Any:
    names = " AND ".join(f"x = :{name}" for name in params)
    entry = Catalog.from_dict(
        catalog(query(sql=sql or f"SELECT a FROM t WHERE {names}", params=params))
    ).queries[0]
    return entry.bind(given)


def test_values_are_converted_to_the_type_that_is_bound() -> None:
    got = bound(
        {
            "d": {"type": "date"},
            "i": {"type": "integer"},
            "n": {"type": "number"},
            "b": {"type": "boolean"},
            "s": {"type": "string"},
        },
        {"d": "2026-01-31", "i": 5, "n": 2.5, "b": False, "s": "hi"},
    )
    import datetime  # noqa: PLC0415

    assert got == {"d": datetime.date(2026, 1, 31), "i": 5, "n": 2.5, "b": False, "s": "hi"}


@pytest.mark.parametrize(
    ("param", "value", "message"),
    [
        ({"type": "integer"}, True, "must be an integer"),
        ({"type": "integer"}, 1.5, "must be an integer"),
        ({"type": "integer"}, "5", "must be an integer"),
        ({"type": "integer"}, 2**70, "must be an integer"),
        ({"type": "integer", "minimum": 1}, 0, "at least 1"),
        ({"type": "integer", "maximum": 10}, 11, "at most 10"),
        ({"type": "number"}, True, "must be a number"),
        ({"type": "number"}, float("nan"), "finite"),
        ({"type": "number"}, float("inf"), "finite"),
        ({"type": "boolean"}, 1, "true or false"),
        ({"type": "boolean"}, "true", "true or false"),
        ({"type": "string"}, 5, "must be a string"),
        ({"type": "string", "max_length": 3}, "abcd", "longer than 3"),
        ({"type": "string"}, "a\x00b", "NUL"),
        ({"type": "string", "enum": ["a", "b"]}, "c", "one of the values"),
        ({"type": "date"}, "2026-13-01", "YYYY-MM-DD"),
        ({"type": "date"}, "2026-1-5", "YYYY-MM-DD"),
        ({"type": "date"}, "2026-01-01T00:00:00", "YYYY-MM-DD"),
        ({"type": "date"}, 20260101, "must be a string"),
    ],
)
def test_bad_values_are_refused(param: dict[str, Any], value: Any, message: str) -> None:
    with pytest.raises(CatalogError, match=message):
        bound({"p": param}, {"p": value})


def test_unknown_missing_default_and_optional() -> None:
    params = {
        "needed": {"type": "string"},
        "fallback": {"type": "integer", "default": 7},
        "maybe": {"type": "string", "required": False},
    }
    sql = "SELECT a FROM t WHERE x = :needed AND y = :fallback AND z = :maybe"
    assert bound(params, {"needed": "a"}, sql) == {"needed": "a", "fallback": 7, "maybe": None}
    with pytest.raises(CatalogError, match=r"missing parameter\(s\): needed"):
        bound(params, {}, sql)
    with pytest.raises(CatalogError, match=r"unknown parameter\(s\): extra"):
        bound(params, {"needed": "a", "extra": 1}, sql)


def test_error_messages_never_hold_the_value() -> None:
    for param, value in (
        ({"type": "integer"}, SECRET),
        ({"type": "date"}, SECRET),
        ({"type": "string", "enum": ["a"]}, SECRET),
        ({"type": "boolean"}, SECRET),
    ):
        with pytest.raises(CatalogError) as caught:
            bound({"p": param}, {"p": value})
        assert SECRET not in str(caught.value)
    with pytest.raises(CatalogError) as unknown:
        bound({"p": {"type": "string"}}, {"p": "a", SECRET: 1})
    assert SECRET in str(unknown.value)  # the NAME of an unknown parameter is shown, a value never


# --- binding ------------------------------------------------------------------------------


@pytest.mark.parametrize("dialect", ["postgres", "mysql", "tsql", "sqlite"])
def test_only_real_placeholders_bind_and_every_other_colon_is_escaped(dialect: str) -> None:
    guard_sql = {
        "postgres": "SELECT '12:30'::time AS t, a FROM t WHERE x = %(since)s AND s = 'a:b :c'",
        "mysql": "SELECT '12:30' AS t, a FROM t WHERE x = :since AND s = 'a:b :c'",
        "tsql": "SELECT '12:30' AS t, a FROM t WHERE x = :since AND s = 'a:b :c'",
        "sqlite": "SELECT '12:30' AS t, a FROM t WHERE x = :since AND s = 'a:b :c'",
    }[dialect]
    text, names = to_bound(guard_sql, dialect)
    assert names == {"since": 1}
    assert len(re.findall(r"(?<!\\):since", text)) == 1
    assert "'12\\:30'" in text and "'a\\:b \\:c'" in text


def test_colons_in_a_row_filter_value_cannot_become_parameters() -> None:
    text, names = to_bound("SELECT a FROM t WHERE tenant = 'x:since' AND d >= :since", "sqlite")
    assert names == {"since": 1} and "'x\\:since'" in text
    assert len(re.findall(r"(?<!\\):since", text)) == 1


def test_an_unnamed_parameter_cannot_be_bound() -> None:
    with pytest.raises(CatalogError, match="only :name"):
        to_bound("SELECT a FROM t WHERE x = ?", "sqlite")
    assert placeholders_of("SELECT :a, :b, :a", "sqlite") == {"a", "b"}
    assert placeholder_counts("SELECT :a, :b, :a", "sqlite") == {"a": 2, "b": 1}


# --- the MCP tools, on SQLite -------------------------------------------------------------

SCHEMA = """
CREATE TABLE customers (id INTEGER PRIMARY KEY, tenant_id TEXT, name TEXT, email TEXT);
CREATE TABLE invoices (id INTEGER PRIMARY KEY, tenant_id TEXT, customer_id INT, issued_at TEXT,
                       total NUMERIC, discount NUMERIC);
INSERT INTO customers VALUES (1, 't1', 'Ana', 'ana@acme.test'), (2, 't1', 'Luis', 'luis@x.test'),
                             (3, 't2', 'Eva', 'eva@y.test');
INSERT INTO invoices VALUES (1, 't1', 1, '2026-01-10', 100, 10), (2, 't1', 1, '2026-01-20', 200, 0),
  (3, 't1', 2, '2026-02-05', 150, 15), (4, 't1', 2, '2026-02-25', 50, 0),
  (5, 't1', 1, '2026-03-02', 300, 30), (6, 't2', 3, '2026-01-15', 999, 99);
"""
CATALOG = {
    "version": "7",
    "dialect": "sqlite",
    "queries": [
        {
            "id": "net_sales",
            "description": "Net sales by month.",
            "params": {"since": {"type": "date", "required": True}},
            "sql": "SELECT substr(issued_at, 1, 7) AS month, SUM(total - discount) AS net "
            "FROM invoices WHERE issued_at >= :since GROUP BY 1 ORDER BY 1",
        },
        {
            "id": "people",
            "description": "Customers by name pattern.",
            "roles": ["manager"],
            "params": {"pattern": {"type": "string", "max_length": 20}},
            "sql": "SELECT name, email FROM customers WHERE name LIKE :pattern ORDER BY name",
        },
        {
            "id": "all_invoices",
            "description": "Every invoice id.",
            "params": {"floor": {"type": "integer", "default": 0}},
            "sql": "SELECT id FROM invoices WHERE id > :floor ORDER BY id",
        },
    ],
}


def policy(**changes: Any) -> GuardPolicy:
    values: dict[str, Any] = {
        "dialect": "sqlite",
        "tables": {"invoices", "customers"},
        "row_filters": {
            "invoices": "tenant_id = {user.tenant}",
            "customers": "tenant_id = {user.tenant}",
        },
        "masked_columns": {"customers.email": "partial"},
        "max_rows": 100,
    }
    values.update(changes)
    return GuardPolicy(**values)


@pytest.fixture
def url(tmp_path: Path) -> str:
    path = tmp_path / "c.db"
    with sqlite3.connect(path) as conn:
        conn.executescript(SCHEMA)
    conn.close()
    return f"sqlite:///{path}"


def server(url: str, **options: Any) -> Any:
    options.setdefault("context", {"user": {"tenant": "t1"}})
    options.setdefault("catalog", CATALOG)
    return create_server(
        options.pop("policy", policy()), url, **{**options, "catalog": _cat(options)}
    )


def _cat(options: dict[str, Any]) -> Catalog:
    given = options.get("catalog", CATALOG)
    return given if isinstance(given, Catalog) else Catalog.from_dict(given)


def call(srv: Any, tool: str, **args: Any) -> CallToolResult:
    async def go() -> CallToolResult:
        async with Client(srv) as client:
            return await client.call_tool(tool, args)

    return anyio.run(go)


def run(srv: Any, query_id: str, parameters: dict[str, Any] | None = None) -> CallToolResult:
    return call(srv, "run_verified_query", query_id=query_id, parameters=parameters)


def ok(result: CallToolResult) -> dict[str, Any]:
    assert not result.is_error, result.content
    assert result.structured_content is not None
    return dict(result.structured_content)


def message(result: CallToolResult) -> str:
    assert result.is_error
    return "".join(getattr(block, "text", "") for block in result.content)


def test_the_tools_exist_only_when_there_is_a_catalog(url: str) -> None:
    async def names(srv: Any) -> set[str]:
        async with Client(srv) as client:
            return {t.name for t in (await client.list_tools()).tools}

    with_catalog = anyio.run(names, server(url))
    assert {"list_verified_queries", "run_verified_query", "query"} <= with_catalog
    without = anyio.run(names, create_server(policy(), url, context={"user": {"tenant": "t1"}}))
    assert "list_verified_queries" not in without and "run_verified_query" not in without
    assert message(call(create_server(policy(), url), "query", sql="DELETE FROM invoices"))


def test_query_keeps_its_contract_when_a_catalog_is_on(url: str) -> None:
    out = ok(call(server(url), "query", sql="SELECT id FROM invoices ORDER BY id LIMIT 2"))
    assert out["rows"] == [[1], [2]] and out["truncated"] is False
    assert "query_id" not in out


def test_discovery_lists_what_the_role_may_run(url: str) -> None:
    listed = ok(call(server(url), "list_verified_queries"))
    assert listed["catalog_version"] == "7"
    assert [q["id"] for q in listed["queries"]] == ["net_sales", "all_invoices"]
    assert listed["queries"][0]["parameters"]["required"] == ["since"]
    manager = ok(call(server(url, role="manager"), "list_verified_queries"))
    assert [q["id"] for q in manager["queries"]] == ["net_sales", "people", "all_invoices"]


def test_a_verified_query_runs_with_its_values_bound(url: str) -> None:
    out = ok(run(server(url), "net_sales", {"since": "2026-01-01"}))
    assert out["rows"] == [["2026-01", 290], ["2026-02", 185], ["2026-03", 270]]
    assert out["query_id"] == "net_sales" and out["catalog_version"] == "7"
    assert out["rewrites"]["row_filters"] == ["invoices"]  # t2's 999 never appears


def test_the_tenant_comes_from_the_trusted_context_only(url: str) -> None:
    other = server(url, context={"user": {"tenant": "t2"}})
    assert ok(run(other, "net_sales", {"since": "2026-01-01"}))["rows"] == [["2026-01", 900]]
    colon = server(url, context={"user": {"tenant": "t:1"}})
    assert ok(run(colon, "net_sales", {"since": "2026-01-01"}))["rows"] == []  # no tenant "t:1"


def test_masks_and_the_row_limit_still_apply(url: str) -> None:
    manager = server(url, role="manager", policy=policy(max_rows=1))
    out = ok(run(manager, "people", {"pattern": "%"}))
    assert out["rows"] == [["Ana", "an***"]]
    assert out["truncated"] is True and out["rewrites"]["masked_columns"] == {
        "customers.email": "partial"
    }
    assert "ana@acme.test" not in json.dumps(out)


def test_an_unauthorized_role_cannot_discover_or_invoke(url: str) -> None:
    analyst = server(url)  # no role
    missing = message(run(analyst, "no_such_query"))
    hidden = message(run(analyst, "people", {"pattern": "%"}))
    assert missing == hidden and "no verified query" in missing  # no hint that it exists
    assert "people" not in json.dumps(ok(call(analyst, "list_verified_queries")))


def test_invalid_parameters_are_refused_before_anything_runs(url: str) -> None:
    srv = server(url)
    for given, expected in (
        (None, "missing parameter"),
        ({}, "missing parameter"),
        ({"since": "yesterday"}, "YYYY-MM-DD"),
        ({"since": "2026-01-01", "extra": 1}, "unknown parameter"),
        ({"since": 20260101}, "must be a string"),
    ):
        text = message(run(srv, "net_sales", given))
        assert text.startswith("Error executing tool run_verified_query: invalid_parameters:")
        assert expected in text


def test_a_value_is_data_never_sql(url: str) -> None:
    hostile = "x'; DROP TABLE t;--"  # 19 characters: within max_length 20
    srv = server(url, role="manager")
    out = ok(run(srv, "people", {"pattern": hostile}))
    assert out["rows"] == []
    assert ok(run(srv, "net_sales", {"since": "2026-01-01"}))["rows"]  # the table is still there
    with sqlite3.connect(url.removeprefix("sqlite:///")) as conn:
        assert conn.execute("SELECT COUNT(*) FROM invoices").fetchone() == (6,)


def test_a_default_is_used_when_the_caller_gives_none(url: str) -> None:
    out = ok(run(server(url), "all_invoices"))
    assert [r[0] for r in out["rows"]] == [1, 2, 3, 4, 5]
    assert [r[0] for r in ok(run(server(url), "all_invoices", {"floor": 3}))["rows"]] == [4, 5]


def test_audit_events_carry_the_id_and_version_and_never_a_value_or_a_row(url: str) -> None:
    events: list[Any] = []
    srv = server(url, audit=events.append, role="manager")
    ok(run(srv, "people", {"pattern": SECRET}))
    ok(run(srv, "net_sales", {"since": "2026-01-01"}))
    assert [(e.catalog_query, e.catalog_version) for e in events] == [
        ("people", "7"),
        ("net_sales", "7"),
    ]
    dump = json.dumps([e.to_dict() for e in events])
    assert SECRET not in dump and "Ana" not in dump and "ana@acme.test" not in dump
    assert "2026-01-01" not in dump  # a value is not in the event, even with raw SQL on
    with_sql = AuditLog(events.append, include_sql="raw")
    events.clear()
    raw = server(url, audit=with_sql, role="manager")
    ok(run(raw, "people", {"pattern": SECRET}))
    assert SECRET not in json.dumps([e.to_dict() for e in events]) and ":pattern" in str(
        events[0].sql
    )
    plain: list[Any] = []
    ok(call(server(url, audit=plain.append), "query", sql="SELECT id FROM invoices LIMIT 1"))
    assert plain[0].catalog_query is None and "catalog_query" not in plain[0].to_dict()


# --- startup validation -------------------------------------------------------------------


def test_a_catalog_the_policy_refuses_stops_the_server_at_startup(url: str) -> None:
    bad = {
        **CATALOG,
        "queries": [query(id="spy", sql="SELECT secret FROM vault WHERE x = :since")],
    }
    with pytest.raises(
        CatalogError, match=r"query spy is refused by the policy \(table_not_allowed"
    ):
        server(url, catalog=bad)
    nothing_left = {
        **CATALOG,
        "queries": [query(id="spy", sql="SELECT 1 FROM invoices WHERE issued_at >= :since")],
    }
    server(url, catalog=nothing_left)  # a harmless one is fine


def test_a_limit_given_as_a_parameter_is_explained_at_startup(url: str) -> None:
    limited = {
        **CATALOG,
        "queries": [
            query(
                id="top",
                sql="SELECT id FROM invoices LIMIT :n",
                params={"n": {"type": "integer"}},
            )
        ],
    }
    with pytest.raises(CatalogError, match="write a number instead"):
        server(url, catalog=limited)


def test_the_dialect_and_the_roles_are_checked(url: str) -> None:
    with pytest.raises(CatalogError, match="written for postgres but the policy uses sqlite"):
        server(url, catalog={**CATALOG, "dialect": "postgres"})
    roles = PolicySet.from_dict(
        {"base": {"dialect": "sqlite", "tables": ["invoices"]}, "roles": {"a": {}}}
    )
    typo = {**CATALOG, "queries": [query(roles=["admn"])]}
    from sqlguardllm.mcp_server import _validate_catalog  # noqa: PLC0415

    with pytest.raises(CatalogError, match=r"unknown role\(s\): admn"):
        _validate_catalog(
            Catalog.from_dict(typo),
            roles.guard("a"),
            None,
            role="a",
            policy_set=roles,
            authenticated=True,
        )


def test_check_against_policy_returns_what_the_role_can_run() -> None:
    guard = PolicySet.from_file(EXAMPLES / "policy.yaml").guard("analyst")
    loaded = Catalog.from_file(EXAMPLES / "catalog.yaml")
    ctx = json.loads((EXAMPLES / "context.json").read_text())
    assert [q.id for q in check_against_policy(loaded, guard, ctx, "analyst")] == [
        "net_sales_by_month",
        "top_customers_by_net_sales",
    ]


# --- the command --------------------------------------------------------------------------


def cli(*args: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    return main(list(args), stdout=out, stderr=err), out.getvalue(), err.getvalue()


def test_the_command_checks_the_example_for_both_roles() -> None:
    base = [
        "catalog",
        "check",
        str(EXAMPLES / "catalog.yaml"),
        "--policy",
        str(EXAMPLES / "policy.yaml"),
        "--context",
        f"@{EXAMPLES / 'context.json'}",
    ]
    for role, count in (("analyst", 2), ("manager", 3)):
        code, out, err = cli(*base, "--role", role)
        assert code == 0, err
        assert f"ok: {count} queries pass the policy for role {role}" in out
    code, _out, err = cli(*base)
    assert code == 2 and "needs --role" in err


def test_the_command_exit_codes(tmp_path: Path) -> None:
    code, out, _err = cli("catalog", "check", str(EXAMPLES / "catalog.yaml"))
    assert code == 0 and "3 queries" in out  # no policy: the file alone is checked
    broken = tmp_path / "broken.yaml"
    broken.write_text(yaml.safe_dump(catalog(query(), query())))
    code, _out, err = cli("catalog", "check", str(broken))
    assert code == 2 and "duplicate query id" in err and "Traceback" not in err
    refused = tmp_path / "refused.yaml"
    refused.write_text(
        yaml.safe_dump(
            catalog(query(sql="SELECT x FROM vault WHERE d >= :since"), dialect="sqlite")
        )
    )
    narrow = tmp_path / "policy.yaml"
    narrow.write_text("dialect: sqlite\ntables: [invoices]\n")
    code, out, _err = cli("catalog", "check", str(refused), "--policy", str(narrow))
    assert code == 1 and "refused: query sales is refused by the policy" in out


def test_a_parameter_used_twice_cannot_lose_a_use_to_the_rewrite(url: str) -> None:
    """`WHERE id > :n LIMIT :n`: the guard replaces the LIMIT, so only one :n is left. That is a
    different query from the one that was reviewed, and it is refused at startup."""
    twice = {
        **CATALOG,
        "queries": [
            query(
                id="top",
                sql="SELECT id FROM invoices WHERE id > :n LIMIT :n",
                params={"n": {"type": "integer"}},
            )
        ],
    }
    with pytest.raises(CatalogError, match="write a number instead"):
        server(url, catalog=twice)


def test_startup_validation_records_no_audit_events(url: str) -> None:
    events: list[Any] = []
    server(url, audit=events.append, role="manager")
    assert events == []
