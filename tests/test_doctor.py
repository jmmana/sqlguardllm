"""``sqlguardllm doctor``: verdicts from fixture catalogs, no write ever sent, no credential out."""

from __future__ import annotations

import io
import json
from collections.abc import Mapping
from typing import Any

import pytest

pytest.importorskip("sqlalchemy")

from sqlguardllm.cli import main
from sqlguardllm.doctor import (
    DoctorError,
    _run_factory,
    inspect_mssql,
    inspect_postgres,
    run_doctor,
)

SECRET = "hunter2-fictional"


def pg_runner(tables: list[dict[str, Any]], **role: Any) -> Any:
    ident = {
        "u": "agent_ro",
        "db": "shop",
        "rolsuper": False,
        "rolcreaterole": False,
        "rolcreatedb": False,
        "rolbypassrls": False,
        "rolreplication": False,
        "db_create": False,
    }
    ident.update(role)
    base = {"i": False, "u": False, "d": False, "t": False, "ci": False, "cu": False, "rls": False}

    def run(sql: str, **params: Any) -> list[Mapping[str, Any]]:
        if "FROM pg_roles r WHERE r.rolname = current_user" in sql:
            return [ident]
        if "pg_write_all_data" in sql:
            return []
        if "FROM pg_namespace" in sql:
            return [{"nspname": "public", "usage": True, "can_create": False}]
        if "FROM pg_class" in sql:
            return [
                {
                    "nspname": "public",
                    "relkind": "r",
                    "owner": "owner",
                    "is_owner": False,
                    **base,
                    **t,
                }
                for t in tables
            ]
        raise AssertionError(sql)

    return run


def test_postgres_read_only_has_no_write_detected() -> None:
    report = inspect_postgres(pg_runner([{"relname": "invoices"}]))
    assert report.verdict == "no_write_access_detected"
    assert report.objects_inspected == 1
    assert report.limits
    assert "Remediation" not in report.render()


def test_postgres_write_is_confirmed_with_objects_and_privileges() -> None:
    report = inspect_postgres(pg_runner([{"relname": "invoices", "i": True, "cu": True}]))
    assert report.verdict == "confirmed_write_access"
    (item,) = report.objects
    assert item.privileges == ["INSERT", "UPDATE (some columns)"]
    text = report.render()
    assert "CONFIRMED WRITE ACCESS" in text and "public.invoices" in text
    assert "REVOKE" in text


def test_postgres_foreign_table_and_empty_scope_are_inconclusive() -> None:
    report = inspect_postgres(pg_runner([{"relname": "remote", "relkind": "f", "i": True}]))
    assert report.verdict == "inconclusive"
    empty = inspect_postgres(pg_runner([]))
    assert empty.verdict == "inconclusive"
    missing = inspect_postgres(pg_runner([{"relname": "t"}]), schemas=["nope"])
    assert missing.verdict == "inconclusive"


def test_postgres_superuser_is_listed_as_elevated() -> None:
    report = inspect_postgres(pg_runner([{"relname": "t", "i": True}], rolsuper=True))
    assert any("SUPERUSER" in item for item in report.elevated)


def mssql_runner(
    perms: dict[str, list[tuple[str, str]]], fail: frozenset[str] = frozenset()
) -> Any:
    def run(sql: str, **params: Any) -> list[Mapping[str, Any]]:
        if "SUSER_SNAME" in sql:
            return [
                {
                    "login_name": "agent_ro",
                    "user_name": "agent_ro",
                    "db": "shop",
                    "sysadmin": 0,
                    "db_owner": 0,
                    "db_datawriter": 1,
                }
            ]
        if "FROM sys.objects" in sql:
            return [
                {"schema_name": "dbo", "object_name": name, "kind": "U ", "owner": "dbo"}
                for name in perms
            ]
        if "fn_my_permissions" in sql:
            name = params["obj"].split(".")[1].strip("[]")
            if name in fail:
                raise RuntimeError("boom")
            return [{"permission_name": p, "subentity_name": c} for p, c in perms[name]]
        raise AssertionError(sql)

    return run


def test_mssql_verdicts() -> None:
    perms = {"a": [("SELECT", ""), ("INSERT", "")], "b": [("SELECT", "")]}
    report = inspect_mssql(mssql_runner(perms))
    assert report.verdict == "confirmed_write_access"
    assert [o.object for o in report.objects if o.status == "write"] == ["dbo.a"]
    assert any("db_datawriter" in item for item in report.elevated)
    clean = inspect_mssql(mssql_runner({"b": [("SELECT", "")]}))
    assert clean.verdict == "no_write_access_detected"
    column = inspect_mssql(mssql_runner({"c": [("UPDATE", "total")]}))
    assert column.objects[0].privileges == ["UPDATE (column total)"]
    unreadable = inspect_mssql(
        mssql_runner({"b": [("SELECT", "")], "x": []}, fail=frozenset({"x"}))
    )
    assert unreadable.verdict == "inconclusive"


def test_json_format_is_complete() -> None:
    report = inspect_postgres(pg_runner([{"relname": "t"}]))
    data = report.to_dict()
    assert {"verdict", "objects", "elevated", "inconclusive", "limits", "remediation"} <= set(data)
    json.dumps(data)


def test_only_reads_and_session_sets_are_sent() -> None:
    sent: list[str] = []

    class Conn:
        def execute(self, statement: Any, params: Any) -> Any:  # pragma: no cover - not reached
            sent.append(str(statement))
            raise AssertionError("must not run")

    run = _run_factory(Conn(), lambda sql: sql)
    for bad in ("INSERT INTO t VALUES (1)", "UPDATE t SET a = 1", "SELECT 1; DROP TABLE t"):
        with pytest.raises(DoctorError):
            run(bad)
    assert not sent


def test_unsupported_engine_and_bad_url() -> None:
    with pytest.raises(DoctorError, match="supports postgresql and mssql"):
        run_doctor(f"sqlite:///{SECRET}.db")
    with pytest.raises(DoctorError, match="not valid") as info:
        run_doctor(f"not a url {SECRET}")
    assert SECRET not in str(info.value)


def test_credentials_never_reach_output_on_failure() -> None:
    out, err = io.StringIO(), io.StringIO()
    url = f"postgresql+psycopg://agent:{SECRET}@127.0.0.1:1/shop"
    code = main(["doctor", "--db", url, "--timeout", "1"], stdout=out, stderr=err)
    assert code == 2
    shown = out.getvalue() + err.getvalue()
    assert SECRET not in shown
    assert "127.0.0.1" not in shown


def test_missing_db_is_a_usage_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    err = io.StringIO()
    assert main(["doctor"], stdout=io.StringIO(), stderr=err) == 2
    assert "--db" in err.getvalue()


def test_help_marks_it_experimental(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["doctor", "--help"]) == 0
    assert "Experimental" in capsys.readouterr().out
