"""``sqlguardllm doctor`` against real engines (#226).

Three identities per engine: a read-only one, one that inherits write access from a role it is a
member of, and an inconclusive scope. PostgreSQL runs when ``SQLGUARD_PG_URL`` is set and SQL
Server when ``SQLGUARD_MSSQL_URL`` is set (both a privileged account, used only for set-up); CI
sets them in the ``doctor`` job of .github/workflows/engines.yml. With
SQLGUARD_REQUIRE_ENGINES=1 a missing engine fails. Passwords here are fictional.
"""

from __future__ import annotations

import io
import json
import os
from collections.abc import Iterator
from typing import Any

import pytest

sa = pytest.importorskip("sqlalchemy")

from sqlguardllm.cli import main  # noqa: E402

RO_PASSWORD = "Fict-ro-1234"
RW_PASSWORD = "Fict-rw-1234"


def _url(env: str, engine: str) -> str:
    url = os.environ.get(env)
    if not url:
        if os.environ.get("SQLGUARD_REQUIRE_ENGINES") == "1":
            pytest.fail(f"{engine}: URL not set")
        pytest.skip(f"{engine}: URL not set")
    return url


def _as(url: str, user: str, password: str, database: str | None = None) -> str:
    parsed = sa.engine.make_url(url).set(username=user, password=password)
    if database:
        parsed = parsed.set(database=database)
    return parsed.render_as_string(hide_password=False)


def _doctor(url: str, *extra: str) -> tuple[int, dict[str, Any], str]:
    out, err = io.StringIO(), io.StringIO()
    code = main(["doctor", "--db", url, "--format", "json", *extra], stdout=out, stderr=err)
    shown = out.getvalue() + err.getvalue()
    assert RO_PASSWORD not in shown and RW_PASSWORD not in shown
    return code, json.loads(out.getvalue()) if out.getvalue() else {}, shown


def _run_all(eng: Any, statements: list[str]) -> None:
    for statement in statements:
        with eng.begin() as conn:
            conn.execute(sa.text(statement))


@pytest.fixture
def pg_urls() -> Iterator[tuple[str, str]]:
    admin = _url("SQLGUARD_PG_URL", "postgres")
    eng = sa.create_engine(admin)
    drop = [
        "DROP SCHEMA IF EXISTS sg_doc_ro CASCADE",
        "DROP SCHEMA IF EXISTS sg_doc_w CASCADE",
        "DROP SCHEMA IF EXISTS sg_doc_f CASCADE",
        "DROP SERVER IF EXISTS sg_doc_srv CASCADE",
        "DROP FOREIGN DATA WRAPPER IF EXISTS sg_doc_fdw CASCADE",
        "DROP ROLE IF EXISTS sg_doc_member",
        "DROP ROLE IF EXISTS sg_doc_agent",
        "DROP ROLE IF EXISTS sg_doc_writers",
    ]
    _run_all(eng, drop)
    _run_all(
        eng,
        [
            "CREATE ROLE sg_doc_writers NOLOGIN",
            f"CREATE ROLE sg_doc_agent LOGIN PASSWORD '{RO_PASSWORD}'",
            f"CREATE ROLE sg_doc_member LOGIN PASSWORD '{RW_PASSWORD}' IN ROLE sg_doc_writers",
            "CREATE SCHEMA sg_doc_ro",
            "CREATE TABLE sg_doc_ro.items (id int)",
            "CREATE SCHEMA sg_doc_w",
            "CREATE TABLE sg_doc_w.items (id int)",
            "CREATE SCHEMA sg_doc_f",
            "CREATE FOREIGN DATA WRAPPER sg_doc_fdw",
            "CREATE SERVER sg_doc_srv FOREIGN DATA WRAPPER sg_doc_fdw",
            "CREATE FOREIGN TABLE sg_doc_f.remote (id int) SERVER sg_doc_srv",
            "GRANT USAGE ON SCHEMA sg_doc_ro, sg_doc_w, sg_doc_f TO sg_doc_agent, sg_doc_member",
            "GRANT SELECT ON ALL TABLES IN SCHEMA sg_doc_ro, sg_doc_w, sg_doc_f TO sg_doc_agent",
            "GRANT SELECT ON ALL TABLES IN SCHEMA sg_doc_w TO sg_doc_writers",
            "GRANT INSERT, UPDATE ON sg_doc_w.items TO sg_doc_writers",
            "GRANT INSERT ON sg_doc_f.remote TO sg_doc_agent",
        ],
    )
    yield _as(admin, "sg_doc_agent", RO_PASSWORD), _as(admin, "sg_doc_member", RW_PASSWORD)
    _run_all(eng, drop)
    eng.dispose()


def test_postgres_read_only_identity(pg_urls: tuple[str, str]) -> None:
    code, report, _ = _doctor(pg_urls[0], "--schema", "sg_doc_ro")
    assert code == 0
    assert report["verdict"] == "no_write_access_detected"
    assert report["identity"] == "sg_doc_agent"
    assert [o["object"] for o in report["objects"]] == ["sg_doc_ro.items"]
    assert report["limits"]


def test_postgres_inherited_write_access(pg_urls: tuple[str, str]) -> None:
    code, report, _ = _doctor(pg_urls[1], "--schema", "sg_doc_w")
    assert code == 1
    assert report["verdict"] == "confirmed_write_access"
    (item,) = [o for o in report["objects"] if o["status"] == "write"]
    assert item["object"] == "sg_doc_w.items"
    assert item["privileges"] == ["INSERT", "UPDATE"]


def test_postgres_inconclusive_scopes(pg_urls: tuple[str, str]) -> None:
    code, report, _ = _doctor(pg_urls[0], "--schema", "sg_doc_f")
    assert code == 3 and report["verdict"] == "inconclusive"
    assert report["objects"][0]["kind"] == "foreign table"
    code, report, _ = _doctor(pg_urls[0], "--schema", "sg_doc_missing")
    assert code == 3 and report["verdict"] == "inconclusive"


def test_postgres_writes_nothing(pg_urls: tuple[str, str]) -> None:
    eng = sa.create_engine(os.environ["SQLGUARD_PG_URL"])
    with eng.connect() as conn:
        before = conn.execute(sa.text("SELECT count(*) FROM sg_doc_w.items")).scalar()
    _doctor(pg_urls[1], "--schema", "sg_doc_w")
    with eng.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM sg_doc_w.items")).scalar() == before
    eng.dispose()


def test_postgres_credentials_not_printed_on_failure(pg_urls: tuple[str, str]) -> None:
    bad = sa.engine.make_url(pg_urls[0]).set(password=RW_PASSWORD, host="127.0.0.1", port=1)
    out, err = io.StringIO(), io.StringIO()
    url = bad.render_as_string(hide_password=False)
    assert main(["doctor", "--db", url, "--timeout", "1"], stdout=out, stderr=err) == 2
    assert RW_PASSWORD not in out.getvalue() + err.getvalue()


@pytest.fixture
def mssql_urls() -> Iterator[tuple[str, str]]:
    admin = _url("SQLGUARD_MSSQL_URL", "mssql")
    master = sa.create_engine(admin, isolation_level="AUTOCOMMIT")
    _run_all(master, ["DROP DATABASE IF EXISTS sg_doctor"])
    for login in ("sg_doc_agent", "sg_doc_member"):
        _run_all(master, [f"IF SUSER_ID('{login}') IS NOT NULL DROP LOGIN {login}"])
    _run_all(master, ["CREATE DATABASE sg_doctor"])
    db = sa.create_engine(_as(admin, "sa", sa.engine.make_url(admin).password or "", "sg_doctor"))
    _run_all(
        master,
        [
            f"CREATE LOGIN sg_doc_agent WITH PASSWORD = '{RO_PASSWORD}', CHECK_POLICY = OFF",
            f"CREATE LOGIN sg_doc_member WITH PASSWORD = '{RW_PASSWORD}', CHECK_POLICY = OFF",
        ],
    )
    _run_all(
        db,
        [
            "CREATE USER sg_doc_agent FOR LOGIN sg_doc_agent",
            "CREATE USER sg_doc_member FOR LOGIN sg_doc_member",
            "CREATE ROLE sg_doc_writers",
            "ALTER ROLE sg_doc_writers ADD MEMBER sg_doc_member",
            "EXEC('CREATE SCHEMA sg_doc_ro')",
            "EXEC('CREATE SCHEMA sg_doc_w')",
            "CREATE TABLE sg_doc_ro.items (id int)",
            "CREATE TABLE sg_doc_w.items (id int)",
            "GRANT SELECT ON SCHEMA::sg_doc_ro TO sg_doc_agent",
            "GRANT SELECT ON SCHEMA::sg_doc_w TO sg_doc_agent, sg_doc_member",
            "GRANT INSERT, UPDATE ON SCHEMA::sg_doc_w TO sg_doc_writers",
        ],
    )
    yield (
        _as(admin, "sg_doc_agent", RO_PASSWORD, "sg_doctor"),
        _as(admin, "sg_doc_member", RW_PASSWORD, "sg_doctor"),
    )
    db.dispose()
    _run_all(master, ["ALTER DATABASE sg_doctor SET SINGLE_USER WITH ROLLBACK IMMEDIATE"])
    _run_all(master, ["DROP DATABASE sg_doctor"])
    for login in ("sg_doc_agent", "sg_doc_member"):
        _run_all(master, [f"DROP LOGIN {login}"])
    master.dispose()


def test_mssql_read_only_identity(mssql_urls: tuple[str, str]) -> None:
    code, report, _ = _doctor(mssql_urls[0], "--schema", "sg_doc_ro")
    assert code == 0 and report["verdict"] == "no_write_access_detected"
    assert [o["object"] for o in report["objects"]] == ["sg_doc_ro.items"]


def test_mssql_inherited_write_access(mssql_urls: tuple[str, str]) -> None:
    code, report, _ = _doctor(mssql_urls[1], "--schema", "sg_doc_w")
    assert code == 1 and report["verdict"] == "confirmed_write_access"
    (item,) = [o for o in report["objects"] if o["status"] == "write"]
    assert item["object"] == "sg_doc_w.items"
    assert {"INSERT", "UPDATE"} <= set(item["privileges"])


def test_mssql_inconclusive_scope(mssql_urls: tuple[str, str]) -> None:
    code, report, _ = _doctor(mssql_urls[0], "--schema", "sg_doc_missing")
    assert code == 3 and report["verdict"] == "inconclusive"
