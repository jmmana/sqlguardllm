"""The questions of eleven ERPs on real databases, with and without the guard.

Two databases hold the same invented ERP: one with the rows of every company, one with only those
of one company. Each question, guarded and run on the first, must return what the plain question
returns on the second. SAP Business One on SAP HANA has its own test, ``test_hana_engines.py``.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

import pytest

sa = pytest.importorskip("sqlalchemy")

import erp_questions as erp  # noqa: E402
import more_erp_questions as more  # noqa: E402

from sqlguardllm import Guard, Policy  # noqa: E402

ALL, ONE = "erp_all", "erp_one"
_TYPES = {
    "postgres": {
        "int": "INT", "num": "NUMERIC(18,2)", "text": "VARCHAR(200)", "bool": "BOOLEAN",
        "date": "DATE", "ts": "TIMESTAMP", "json": "JSONB",
    },
    "mariadb": {"int": "INT", "num": "DECIMAL(18,2)", "text": "VARCHAR(140)", "date": "DATE"},
    "oracle": {
        "int": "NUMBER(10)", "num": "NUMBER(18,2)", "text": "VARCHAR2(200)", "date": "DATE",
    },
    "tsql": {
        "TIMESTAMP": "DATETIME", "INTEGER": "INT", "int": "INT", "num": "DECIMAL(18,2)",
        "text": "NVARCHAR(200)", "ts": "DATETIME",
    },
}  # fmt: skip


@dataclass(frozen=True)
class Erp:
    name: str
    dialect: str
    url: str  # environment variable
    driver: str
    columns: dict[str, dict[str, str]]
    rows: Callable[[], erp.Rows]
    company: str | dict[str, str]  # its column: one name, or one per table
    questions: tuple[str, ...]
    default_schema: str | None = None
    value: int | str = erp.COMPANY

    def filtered(self) -> dict[str, str]:
        """The tables with rows of several companies, and the column that says whose they are."""
        if isinstance(self.company, dict):
            return self.company
        return {name: self.company for name, cols in self.columns.items() if self.company in cols}


def _last(columns: dict[str, dict[str, str]], *shared: str) -> dict[str, str]:
    return {name: list(cols)[-1] for name, cols in columns.items() if name not in shared}


ERPS = {
    item.name: item
    for item in (
        Erp("odoo", "postgres", "SQLGUARD_PG_URL", "postgresql+psycopg", erp.ODOO_COLUMNS,
            erp.odoo_rows, "company_id", erp.ODOO, ALL),
        Erp("business_one", "tsql", "SQLGUARD_MSSQL_URL", "mssql+pymssql",
            erp.BUSINESS_ONE_COLUMNS, erp.business_one_rows, "BPLId", erp.BUSINESS_ONE, "dbo"),
        Erp("erpnext", "mariadb", "SQLGUARD_MARIADB_URL", "mariadb+pymysql",
            erp.ERPNEXT_COLUMNS, erp.erpnext_rows, "company", erp.ERPNEXT),
        Erp("ebs", "oracle", "SQLGUARD_ORACLE_URL", "oracle+oracledb", erp.EBS_COLUMNS,
            erp.ebs_rows, "org_id", erp.EBS, "erp_all"),
        Erp("business_central", "tsql", "SQLGUARD_MSSQL_URL", "mssql+pymssql",
            more.BUSINESS_CENTRAL_COLUMNS, more.business_central_rows, {},
            more.BUSINESS_CENTRAL, "dbo"),
        Erp("dynamics", "tsql", "SQLGUARD_MSSQL_URL", "mssql+pymssql", more.DYNAMICS_COLUMNS,
            more.dynamics_rows, "DATAAREAID", more.DYNAMICS, "dbo", "usmf"),
        Erp("siesa", "tsql", "SQLGUARD_MSSQL_URL", "mssql+pymssql", more.SIESA_COLUMNS,
            more.siesa_rows, _last(more.SIESA_COLUMNS), more.SIESA, "dbo"),
        Erp("protheus", "tsql", "SQLGUARD_MSSQL_URL", "mssql+pymssql", more.PROTHEUS_COLUMNS,
            more.protheus_rows, _last(more.PROTHEUS_COLUMNS, "SA1010"), more.PROTHEUS, "dbo", "01"),
        Erp("dolibarr", "mariadb", "SQLGUARD_MARIADB_URL", "mariadb+pymysql",
            more.DOLIBARR_COLUMNS, more.dolibarr_rows, "entity", more.DOLIBARR),
        Erp("jde", "oracle", "SQLGUARD_ORACLE_URL", "oracle+oracledb", more.JDE_COLUMNS,
            more.jde_rows, _last(more.JDE_COLUMNS, "F0101"), more.JDE, "erp_all", "00001"),
        Erp("peoplesoft", "oracle", "SQLGUARD_ORACLE_URL", "oracle+oracledb",
            more.PEOPLESOFT_COLUMNS, more.peoplesoft_rows, _last(more.PEOPLESOFT_COLUMNS),
            more.PEOPLESOFT, "erp_all", "US001"),
    )
}  # fmt: skip


def _quoted(item: Erp, name: str) -> str:
    return f"`{name}`" if item.dialect == "mariadb" else name


def _enter(item: Erp, space: str) -> str:
    return {
        "postgres": f"SET search_path TO {space}, public",
        "tsql": f"USE {space}",
        "mariadb": f"USE {space}",
        "oracle": f"ALTER SESSION SET CURRENT_SCHEMA = {space}",
    }[item.dialect]


def _prepare(item: Erp, space: str) -> list[str]:
    if item.dialect == "postgres":
        return [f"DROP SCHEMA IF EXISTS {space} CASCADE", f"CREATE SCHEMA {space}"]
    if item.dialect == "oracle":
        return [
            f"DROP USER IF EXISTS {space} CASCADE",
            f"CREATE USER {space} NO AUTHENTICATION QUOTA UNLIMITED ON users",
        ]
    if item.dialect == "tsql":  # the server can still be closing the session of the ERP before
        alone = f"ALTER DATABASE {space} SET SINGLE_USER WITH ROLLBACK IMMEDIATE"
        return [
            "USE master",
            f"IF DB_ID('{space}') IS NOT NULL {alone}",
            f"DROP DATABASE IF EXISTS {space}",
            f"CREATE DATABASE {space}",
        ]
    return [f"DROP DATABASE IF EXISTS {space}", f"CREATE DATABASE {space}"]


class Database:
    """One ERP on its engine. Statements go to the driver as they are written."""

    def __init__(self, item: Erp) -> None:
        url = sa.engine.make_url(os.environ[item.url]).set(drivername=item.driver)
        if item.dialect == "oracle":
            service = url.database or ""
            url = url._replace(database=None).update_query_dict({"service_name": service})
        self.item = item
        self.engine = sa.create_engine(url, isolation_level="AUTOCOMMIT")
        self.connection = self.engine.connect().execution_options(no_parameters=True)

    def do(self, sql: str) -> Any:
        return self.connection.exec_driver_sql(sql)

    def seed(self) -> None:
        item = self.item
        for space in (ALL, ONE):
            for statement in _prepare(item, space):
                self.do(statement)
            self.do(_enter(item, space))
            types = _TYPES[item.dialect]
            for table, data in item.rows().items():
                columns = item.columns[table]
                made = ", ".join(f"{name} {types.get(t, t)}" for name, t in columns.items())
                self.do(f"CREATE TABLE {_quoted(item, table)} ({made})")
                every = space == ALL or table not in item.filtered()
                for row in data:
                    if not every and row[-1] != item.value:
                        continue
                    self.do(f"INSERT INTO {_quoted(item, table)} VALUES ({self._values(row)})")

    def _values(self, row: tuple[object, ...]) -> str:
        return ", ".join(self._literal(value) for value in row)

    def _literal(self, value: object) -> str:
        if value is None:
            return "NULL"
        if isinstance(value, bool):
            return str(value).upper()
        if isinstance(value, (int, float)):
            return str(value)
        if self.item.dialect == "oracle" and not isinstance(value, str):
            return f"DATE '{value}'"
        text = value if isinstance(value, str) else value.isoformat()  # type: ignore[attr-defined]
        prefix = "N" if self.item.dialect == "tsql" else ""
        return prefix + "'" + text.replace("'", "''") + "'"

    def rows(self, space: str, sql: str) -> list[str]:
        self.do(_enter(self.item, space))
        return [repr(tuple(row)) for row in self.do(sql).fetchall()]

    def close(self) -> None:
        self.connection.close()
        self.engine.dispose()


_OPEN: dict[str, Database] = {}


def _close_all() -> None:
    for database in _OPEN.values():
        database.close()
    _OPEN.clear()


@pytest.fixture(scope="module", autouse=True)
def _close() -> Iterator[None]:
    yield
    _close_all()


def _database(item: Erp) -> Database:
    wanted = os.environ.get("SQLGUARD_ERP_DIALECTS")  # run.sh sets the URL of every server
    if not os.environ.get(item.url) or (wanted is not None and item.dialect not in wanted.split()):
        if os.environ.get("SQLGUARD_REQUIRE_ENGINES") == "1" and item.dialect != "oracle":
            pytest.fail(f"{item.url} not set")
        pytest.skip(f"{item.dialect}: not started")
    if item.name not in _OPEN:
        _close_all()  # the next ERP replaces the same two databases
        database = Database(item)
        database.seed()
        _OPEN[item.name] = database
    return _OPEN[item.name]


def _guard(item: Erp) -> Guard:
    return Guard(
        Policy(
            dialect=item.dialect,
            tables=[_quoted(item, name) for name in item.columns],
            hidden_columns=["res_partner.signup_token"] if item.name == "odoo" else [],
            row_filters={
                _quoted(item, name): f"{column} = {{company}}"
                for name, column in item.filtered().items()
            },
            default_schema=item.default_schema,
            max_rows=10_000,
        )
    )


@pytest.mark.parametrize(
    ("name", "question"),
    [(item.name, question) for item in ERPS.values() for question in item.questions],
)
def test_the_answer_is_the_one_of_the_company(name: str, question: str) -> None:
    item = ERPS[name]
    only_runs = question.startswith("~ ")
    question = question.removeprefix("~ ")
    result = _guard(item).check(question, {"company": item.value})
    assert result.ok and result.sql, result.messages  # decided without the database

    database = _database(item)
    expected = database.rows(ONE, question.replace(ALL, ONE))
    guarded = database.rows(ALL, result.sql)
    if not only_runs:
        assert sorted(guarded) == sorted(expected)
