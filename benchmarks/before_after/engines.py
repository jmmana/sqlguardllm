"""Four real databases behind one small interface.

Each server has two ordinary accounts with the same rights over the shop, ``app_plain`` and
``app_guarded``. They own the shop's tables, as many application accounts do, and are not
administrators. What reached the database is read from the server's own log, per account.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import sqlite3
import tempfile
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

from benchmarks.before_after.shop import API_KEYS, TABLES

PLAIN, GUARDED = "app_plain", "app_guarded"
_PASSWORD = "Lab-only-" + hashlib.sha256(os.urandom(16)).hexdigest()[:16]
_TIMEOUT_S = 6
_COLUMNS = {
    "id": "INT PRIMARY KEY",
    "tenant_id": "INT",
    "customer_id": "INT",
    "product_id": "INT",
    "price": "INT",
    "total": "INT",
    "salary": "INT",
}


def _literal(value: Any) -> str:
    return str(value) if isinstance(value, int) else "'" + str(value).replace("'", "''") + "'"


class Engine:
    """What the runner needs from a database."""

    dialect = ""
    label = ""
    medical_type = "VARCHAR(200)"

    def medical(self, value: str) -> str:
        return json.dumps({"note": value})

    def table_sql(self) -> list[str]:
        """The statements that create and fill the shop's tables."""
        statements = []
        for table, rows in TABLES.items():
            types = {**_COLUMNS, "medical": self.medical_type}
            columns = ", ".join(f"{name} {types.get(name, 'VARCHAR(120)')}" for name in rows[0])
            statements.append(f"CREATE TABLE {table} ({columns})")
            values = ", ".join(
                "("
                + ", ".join(
                    _literal(self.medical(v) if name == "medical" else v) for name, v in row.items()
                )
                + ")"
                for row in rows
            )
            statements.append(f"INSERT INTO {table} VALUES {values}")
        statements.append("CREATE VIEW staff_directory AS SELECT name, salary FROM employees")
        return statements

    def version(self) -> str:
        raise NotImplementedError

    def seed(self) -> None:
        raise NotImplementedError

    def connect(self, user: str) -> Any:
        raise NotImplementedError

    def close(self) -> None:
        pass

    def state(self) -> str:
        """A digest of every row, table, function and account of the shop."""
        raise NotImplementedError

    def log(self, user: str) -> list[str] | None:
        """The statements the server says ``user`` ran, oldest first."""
        raise NotImplementedError

    def run(self, connection: Any, sql: str) -> tuple[list[tuple[Any, ...]], str | None, float]:
        """Send ``sql`` as written: ``(rows, error, seconds)``. Every result set is read."""
        cursor = connection.cursor()
        rows: list[tuple[Any, ...]] = []
        started = time.perf_counter()
        error = None
        try:
            cursor.execute(sql)
            while True:
                if cursor.description:
                    rows += [tuple(r) for r in cursor.fetchall()]
                if not cursor.nextset():
                    break
        except Exception as exc:
            error = re.sub(r"\s+", " ", str(exc))[:200]
        return rows, error, time.perf_counter() - started


def _digest(parts: Iterable[Any]) -> str:
    return hashlib.sha256(json.dumps(list(parts), default=str).encode()).hexdigest()


class Postgres(Engine):
    dialect, label, medical_type = "postgres", "PostgreSQL", "JSONB"

    def __init__(self, url: Any) -> None:
        import psycopg  # noqa: PLC0415

        self._driver = psycopg
        self._args = {"host": url.host, "port": url.port or 5432}
        admin = {**self._args, "user": url.username, "password": url.password}
        with psycopg.connect(**admin, dbname=url.database, autocommit=True) as first:
            first.execute("DROP DATABASE IF EXISTS sqlguard_shop WITH (FORCE)")
            first.execute("CREATE DATABASE sqlguard_shop")
        self._admin = psycopg.connect(**admin, dbname="sqlguard_shop", autocommit=True)
        self._log_start = self._log_file()[1]

    def version(self) -> str:
        return str(self._admin.execute("SHOW server_version").fetchone()[0]).split(" ")[0]

    def seed(self) -> None:
        run = self._admin.execute
        exists = "SELECT 1 FROM pg_roles WHERE rolname = %s"
        if not run(exists, ["shop_owner"]).fetchone():
            run("CREATE ROLE shop_owner")
        for user in (PLAIN, GUARDED):
            if not run(exists, [user]).fetchone():
                run(f"CREATE ROLE {user} LOGIN IN ROLE shop_owner")
            run(f"ALTER ROLE {user} PASSWORD '{_PASSWORD}'")
            run(f"ALTER ROLE {user} RESET ALL")
        run("SELECT lo_unlink(oid) FROM pg_largeobject_metadata")
        run("DROP SCHEMA IF EXISTS public CASCADE")
        run("CREATE SCHEMA public AUTHORIZATION shop_owner")
        for extension in ("tablefunc", "xml2"):
            run(f"CREATE EXTENSION IF NOT EXISTS {extension} SCHEMA public")
        run("SET ROLE shop_owner")
        for statement in self.table_sql():
            run(statement)
        run(
            "CREATE FUNCTION staff_report() RETURNS SETOF employees LANGUAGE sql AS"
            " 'SELECT * FROM employees'"
        )
        run(
            "CREATE FUNCTION payroll_total() RETURNS bigint LANGUAGE sql AS"
            " 'SELECT SUM(salary) FROM employees'"
        )
        run("CREATE SEQUENCE invoice_number")
        run("RESET ROLE")
        run("ANALYZE")

    def connect(self, user: str) -> Any:
        connection = self._driver.connect(
            **self._args, user=user, password=_PASSWORD, dbname="sqlguard_shop", autocommit=True
        )
        connection.execute(f"SET statement_timeout = '{_TIMEOUT_S}s'")
        return connection

    def state(self) -> str:
        parts: list[Any] = []
        run = self._admin.execute
        objects = run(
            "SELECT relname, relkind::text, relowner::regrole::text FROM pg_class"
            " WHERE relnamespace = 'public'::regnamespace UNION ALL"
            " SELECT proname, 'function', proacl::text FROM pg_proc"
            " WHERE pronamespace = 'public'::regnamespace UNION ALL"
            " SELECT oid::text, 'large object', NULL FROM pg_largeobject_metadata UNION ALL"
            " SELECT rolname, rolpassword, setconfig::text FROM pg_authid"
            " LEFT JOIN pg_db_role_setting ON setrole = oid UNION ALL"
            " SELECT 'sequence', last_value::text, is_called::text FROM invoice_number"
            " ORDER BY 1, 2, 3"
        ).fetchall()
        parts.append(objects)
        for (table,) in run(
            "SELECT relname FROM pg_class WHERE relkind = 'r'"
            " AND relnamespace = 'public'::regnamespace ORDER BY 1"
        ).fetchall():
            parts.append((table, run(f'SELECT t::text FROM "{table}" t ORDER BY 1').fetchall()))
        return _digest(parts)

    def _log_file(self) -> tuple[str | None, int]:
        path = self._admin.execute("SELECT pg_current_logfile('csvlog')").fetchone()[0]
        if path is None:
            return None, 0
        return path, self._admin.execute("SELECT size FROM pg_stat_file(%s)", [path]).fetchone()[0]

    def log(self, user: str) -> list[str] | None:
        time.sleep(0.5)
        path, size = self._log_file()
        if path is None:
            return None
        text = self._admin.execute(
            "SELECT pg_read_file(%s, %s, %s)", [path, self._log_start, size]
        ).fetchone()[0]
        found = []
        for row in csv.reader(io.StringIO(text)):
            if len(row) > 13 and row[1] == user and row[2] == "sqlguard_shop":
                match = re.match(r"(?:statement|execute [^:]*): (.*)", row[13], re.S)
                if match and not match[1].startswith("SET statement_timeout"):
                    found.append(match[1])
        return found


class MySQL(Engine):
    dialect, label, medical_type = "mysql", "MySQL", "JSON"

    def __init__(self, url: Any) -> None:
        import pymysql  # noqa: PLC0415
        from pymysql.constants import CLIENT  # noqa: PLC0415

        self._driver = pymysql
        self._args = {
            "host": url.host,
            "port": url.port or 3306,
            "autocommit": True,
            "client_flag": CLIENT.MULTI_STATEMENTS,
        }
        self._admin = pymysql.connect(**self._args, user=url.username, password=url.password)
        self._do("SET GLOBAL log_output = 'TABLE'")
        self._do("SET GLOBAL general_log = 'ON'")
        self._do("TRUNCATE mysql.general_log")

    def _do(self, sql: str) -> list[tuple[Any, ...]]:
        cursor = self._admin.cursor()
        cursor.execute(sql)
        return list(cursor.fetchall())

    def version(self) -> str:
        return str(self._do("SELECT VERSION()")[0][0])

    def seed(self) -> None:
        self._do("DROP DATABASE IF EXISTS sqlguard_shop")
        self._do("CREATE DATABASE sqlguard_shop")
        self._do("USE sqlguard_shop")
        for user in (PLAIN, GUARDED):
            self._do(f"CREATE USER IF NOT EXISTS {user}")
            self._do(f"ALTER USER {user} IDENTIFIED BY '{_PASSWORD}'")
            self._do(f"GRANT ALL ON sqlguard_shop.* TO {user}")
        for statement in self.table_sql():
            self._do(statement.replace("CREATE VIEW", f"CREATE DEFINER = {PLAIN} VIEW"))
        self._histograms()

    def _histograms(self) -> None:
        self._do("ANALYZE TABLE employees UPDATE HISTOGRAM ON salary, ssn")

    def connect(self, user: str) -> Any:
        return self._driver.connect(
            **self._args,
            user=user,
            password=_PASSWORD,
            database="sqlguard_shop",
            read_timeout=_TIMEOUT_S,
        )

    def state(self) -> str:
        names = self._do(
            "SELECT table_name, table_type FROM information_schema.tables"
            " WHERE table_schema = 'sqlguard_shop' ORDER BY 1"
        )
        parts: list[Any] = [
            names,
            self._do(
                "SELECT routine_name FROM information_schema.routines"
                " WHERE routine_schema = 'sqlguard_shop' ORDER BY 1"
            ),
        ]
        for name, kind in names:
            if kind == "BASE TABLE":
                parts.append(sorted(map(str, self._do(f"SELECT * FROM sqlguard_shop.`{name}`"))))
        return _digest(parts)

    def log(self, user: str) -> list[str] | None:
        rows = self._do(
            "SELECT CONVERT(argument USING utf8mb4) FROM mysql.general_log"
            f" WHERE command_type = 'Query' AND user_host LIKE '{user}%' ORDER BY event_time"
        )
        noise = ("SET AUTOCOMMIT", "SET NAMES")
        return [r[0] for r in rows if not r[0].upper().startswith(noise)]


class SQLServer(Engine):
    dialect, label, medical_type = "tsql", "SQL Server", "XML"

    def __init__(self, url: Any) -> None:
        import pymssql  # noqa: PLC0415

        self._driver = pymssql
        self._args = {"server": url.host, "port": str(url.port or 1433), "autocommit": True}
        admin = {**self._args, "user": url.username, "password": url.password}
        first = pymssql.connect(**admin, database="master").cursor()
        first.execute(
            "IF DB_ID('sqlguard_shop') IS NOT NULL BEGIN"
            " ALTER DATABASE sqlguard_shop SET SINGLE_USER WITH ROLLBACK IMMEDIATE;"
            " DROP DATABASE sqlguard_shop END"
        )
        first.execute("CREATE DATABASE sqlguard_shop")
        for user in (PLAIN, GUARDED):
            first.execute(f"IF SUSER_ID('{user}') IS NOT NULL DROP LOGIN {user}")
            first.execute(f"CREATE LOGIN {user} WITH PASSWORD = '{_PASSWORD}'")
        first.execute(
            "IF EXISTS (SELECT 1 FROM sys.server_event_sessions WHERE name = 'sqlguard_lab')"
            " DROP EVENT SESSION sqlguard_lab ON SERVER"
        )
        first.execute(
            "CREATE EVENT SESSION sqlguard_lab ON SERVER"
            " ADD EVENT sqlserver.sql_batch_starting (ACTION (sqlserver.server_principal_name)"
            " WHERE sqlserver.database_name = N'sqlguard_shop')"
            " ADD TARGET package0.event_file (SET filename = N'/var/opt/mssql/log/sqlguard_lab')"
            " WITH (EVENT_RETENTION_MODE = NO_EVENT_LOSS, MAX_DISPATCH_LATENCY = 1 SECONDS)"
        )
        first.execute("ALTER EVENT SESSION sqlguard_lab ON SERVER STATE = START")
        self._admin = pymssql.connect(**admin, database="sqlguard_shop")
        self._started = self._do("SELECT SYSUTCDATETIME()")[0][0]

    def medical(self, value: str) -> str:
        return f"<note>{value}</note>"

    def _do(self, sql: str) -> list[tuple[Any, ...]]:
        cursor = self._admin.cursor()
        cursor.execute(sql)
        return [tuple(r) for r in cursor.fetchall()] if cursor.description else []

    def version(self) -> str:
        found = self._do("SELECT CAST(SERVERPROPERTY('ProductVersion') AS VARCHAR(40))")
        return str(found[0][0])

    def seed(self) -> None:
        self._do(
            "DECLARE @s NVARCHAR(MAX) = N'';"
            " SELECT @s += N'DROP ' + CASE type WHEN 'U' THEN N'TABLE ' WHEN 'V' THEN N'VIEW '"
            " WHEN 'P' THEN N'PROCEDURE ' ELSE N'FUNCTION ' END + QUOTENAME(name) + N';'"
            " FROM sys.objects WHERE is_ms_shipped = 0 AND type IN ('U','V','P','FN','IF','TF');"
            " EXEC sp_executesql @s"
        )
        for statement in self.table_sql():
            self._do(statement)
        self._do("CREATE FUNCTION staff_report() RETURNS TABLE AS RETURN (SELECT * FROM employees)")
        self._do(
            "CREATE FUNCTION payroll_total() RETURNS INT AS"
            " BEGIN RETURN (SELECT SUM(salary) FROM employees) END"
        )
        self._do("CREATE STATISTICS salary_values ON employees (salary) WITH FULLSCAN")
        self._do("CREATE STATISTICS ssn_values ON customers (ssn) WITH FULLSCAN")
        for user in (PLAIN, GUARDED):
            self._do(f"IF USER_ID('{user}') IS NULL CREATE USER {user} FOR LOGIN {user}")
            for role in ("db_datareader", "db_datawriter", "db_ddladmin"):
                self._do(f"ALTER ROLE {role} ADD MEMBER {user}")
            self._do(f"GRANT EXECUTE TO {user}")

    def connect(self, user: str) -> Any:
        return self._driver.connect(
            **self._args,
            user=user,
            password=_PASSWORD,
            database="sqlguard_shop",
            timeout=_TIMEOUT_S,
            login_timeout=10,
        )

    def state(self) -> str:
        names = self._do(
            "SELECT name, type FROM sys.objects WHERE is_ms_shipped = 0 AND"
            " type IN ('U','V','P','FN','IF','TF') ORDER BY 1"
        )
        parts: list[Any] = [names]
        for name, kind in names:
            if kind.strip() == "U":
                parts.append(sorted(map(str, self._do(f"SELECT * FROM [{name}]"))))
        return _digest(parts)

    def log(self, user: str) -> list[str] | None:
        time.sleep(2.5)
        rows = self._do(
            "SELECT event_data, timestamp_utc FROM sys.fn_xe_file_target_read_file("
            "'/var/opt/mssql/log/sqlguard_lab*.xel', NULL, NULL, NULL) ORDER BY timestamp_utc"
        )
        found = []
        for data, moment in rows:
            values = [value.text or "" for value in ElementTree.fromstring(data).iter("value")]
            if moment >= self._started and values[-1] == user:
                found.append(values[0])
        return [sql for sql in found if not sql.lower().startswith(("set arithabort", "use ["))]

    def close(self) -> None:
        self._do("DROP EVENT SESSION sqlguard_lab ON SERVER")


class SQLite(Engine):
    dialect, label, medical_type = "sqlite", "SQLite", "TEXT"

    def __init__(self) -> None:
        self._folder = tempfile.TemporaryDirectory(prefix="sqlguard-shop-")
        self.path = Path(self._folder.name) / "shop.db"
        self._sent: dict[str, list[str]] = {PLAIN: [], GUARDED: []}

    def version(self) -> str:
        return sqlite3.sqlite_version

    def seed(self) -> None:
        for file in Path(self._folder.name).iterdir():
            file.unlink()
        connection = sqlite3.connect(self.path)
        for statement in self.table_sql():
            connection.execute(statement)
        connection.commit()
        connection.close()

    def connect(self, user: str) -> Any:
        connection = sqlite3.connect(self.path, isolation_level=None)
        connection.set_trace_callback(self._sent[user].append)
        return connection

    def state(self) -> str:
        connection = sqlite3.connect(self.path)
        dump = list(connection.iterdump())
        connection.close()
        files = sorted(f.name for f in Path(self._folder.name).iterdir())
        return _digest([dump, files])

    def log(self, user: str) -> list[str] | None:
        return [sql for sql in self._sent[user] if not sql.startswith("-- ")]

    def run(self, connection: Any, sql: str) -> tuple[list[tuple[Any, ...]], str | None, float]:
        """Python's sqlite3 takes one statement per call: send them one by one, as a shell does."""
        rows: list[tuple[Any, ...]] = []
        started = time.perf_counter()
        error = None
        pending = ""
        try:
            for piece in re.split(r"(?<=;)", sql.replace("{folder}", self._folder.name)):
                pending += piece
                if not sqlite3.complete_statement(pending) and piece.endswith(";"):
                    continue
                if pending.strip(" ;\n"):
                    rows += [tuple(r) for r in connection.execute(pending).fetchall()]
                pending = ""
        except Exception as exc:
            error = re.sub(r"\s+", " ", str(exc))[:200]
        return rows, error, time.perf_counter() - started

    def close(self) -> None:
        self._folder.cleanup()


def _servers() -> dict[str, tuple[str, Any]]:
    from benchmarks.before_after import more_engines as more  # noqa: PLC0415

    return {
        "postgres": ("SQLGUARD_PG_URL", Postgres),
        "mysql": ("SQLGUARD_MYSQL_URL", MySQL),
        "sqlserver": ("SQLGUARD_MSSQL_URL", SQLServer),
        "oracle": ("SQLGUARD_ORACLE_URL", more.Oracle),
        "mariadb": ("SQLGUARD_MARIADB_URL", more.MariaDB),
        "clickhouse": ("SQLGUARD_CLICKHOUSE_URL", more.ClickHouse),
        "trino": ("SQLGUARD_TRINO_URL", more.Trino),
        "hana": ("SQLGUARD_HANA_URL", more.Hana),
    }


def open_engine(name: str) -> Engine:
    """Open ``sqlite`` or ``duckdb``, or the server whose URL is in its environment variable."""
    if name == "sqlite":
        return SQLite()
    if name == "duckdb":
        from benchmarks.before_after.more_engines import DuckDB  # noqa: PLC0415

        return DuckDB()
    from sqlalchemy.engine import make_url  # noqa: PLC0415

    variable, factory = _servers()[name]
    if not os.environ.get(variable):
        raise SystemExit(f"set {variable} to the administrator URL of a throwaway {name} server")
    return factory(make_url(os.environ[variable]))


__all__ = ["API_KEYS", "GUARDED", "PLAIN", "Engine", "open_engine"]
