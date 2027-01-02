"""Oracle, MariaDB, ClickHouse, Trino and DuckDB, behind the interface of ``engines.py``."""

from __future__ import annotations

import contextlib
import json
import re
import shutil
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from benchmarks.before_after.engines import (
    _PASSWORD,
    _TIMEOUT_S,
    GUARDED,
    PLAIN,
    Engine,
    MySQL,
    _digest,
)


def _short(exc: object) -> str:
    return re.sub(r"\s+", " ", str(exc))[:200]


class MariaDB(MySQL):
    dialect, label, medical_type = "mariadb", "MariaDB", "JSON"

    def version(self) -> str:
        return super().version().split("-")[0]

    def _histograms(self) -> None:
        self._do("CREATE SEQUENCE invoice_number")
        self._do("ANALYZE TABLE employees PERSISTENT FOR ALL")


class Oracle(Engine):
    """Both accounts connect as the shop's owner through a proxy, so the audit trail tells them
    apart although they own the same tables."""

    dialect, label = "oracle", "Oracle"

    def __init__(self, url: Any) -> None:
        import oracledb  # noqa: PLC0415

        oracledb.defaults.fetch_lobs = False
        self._driver = oracledb
        self._dsn = f"{url.host}:{url.port or 1521}/{url.database}"
        self._admin = oracledb.connect(user=url.username, password=url.password, dsn=self._dsn)
        self._admin.autocommit = True
        for user in (PLAIN, GUARDED):
            with contextlib.suppress(oracledb.DatabaseError):
                self._do(f"DROP USER {user} CASCADE")
            self._do(f'CREATE USER {user} IDENTIFIED BY "{_PASSWORD}"')
            self._do(f"GRANT CREATE SESSION TO {user}")
        with contextlib.suppress(oracledb.DatabaseError):
            self._do("CREATE AUDIT POLICY sqlguard_lab ACTIONS ALL")
        self._started = self._do(
            "SELECT CAST(SYS_EXTRACT_UTC(SYSTIMESTAMP) AS TIMESTAMP) FROM dual"
        )[0][0]

    def _do(self, sql: str) -> list[tuple[Any, ...]]:
        cursor = self._admin.cursor()
        cursor.execute(sql)
        return [tuple(r) for r in cursor.fetchall()] if cursor.description else []

    def version(self) -> str:
        return str(self._do("SELECT version_full FROM product_component_version")[0][0])

    def seed(self) -> None:
        for sid, serial in self._do("SELECT sid, serial# FROM v$session WHERE username = 'SHOP'"):
            with contextlib.suppress(self._driver.DatabaseError):
                self._do(f"ALTER SYSTEM KILL SESSION '{sid},{serial}' IMMEDIATE")
        for attempt in range(20):
            try:
                self._do("DROP USER IF EXISTS shop CASCADE")
                break
            except self._driver.DatabaseError:
                if attempt == 19:
                    raise
                time.sleep(0.5)
        self._do("CREATE USER shop NO AUTHENTICATION QUOTA UNLIMITED ON users")
        self._do(
            "GRANT CREATE SESSION, CREATE TABLE, CREATE VIEW, CREATE PROCEDURE, CREATE SEQUENCE,"
            " CREATE TYPE TO shop"
        )
        self._do("AUDIT POLICY sqlguard_lab BY shop")
        for user in (PLAIN, GUARDED):
            self._do(f"ALTER USER shop GRANT CONNECT THROUGH {user}")
        self._do("ALTER SESSION SET CURRENT_SCHEMA = shop")
        for statement in self.table_sql():
            self._do(statement)
        self._do(
            "CREATE FUNCTION staff_report RETURN SYS.ODCIVARCHAR2LIST PIPELINED IS BEGIN"
            " FOR r IN (SELECT name || ' ' || salary AS v FROM employees) LOOP PIPE ROW (r.v);"
            " END LOOP; END;"
        )
        self._do(
            "CREATE FUNCTION payroll_total RETURN NUMBER IS n NUMBER; BEGIN"
            " SELECT SUM(salary) INTO n FROM employees; RETURN n; END;"
        )
        self._do("CREATE SEQUENCE invoice_number")
        self._do(
            "BEGIN DBMS_STATS.GATHER_SCHEMA_STATS('SHOP',"
            " method_opt => 'FOR ALL COLUMNS SIZE 254'); END;"
        )
        self._do("ALTER SESSION SET CURRENT_SCHEMA = system")
        time.sleep(4)  # until then AS OF TIMESTAMP finds the tables too new (ORA-01466)

    def _open(self, user: str) -> Any:
        """The listener refuses a connection (ORA-12516) while it counts the ones just closed."""
        for wait in (1, 2, 4, 8, 15):
            try:
                return self._driver.connect(user=user, password=_PASSWORD, dsn=self._dsn)
            except self._driver.OperationalError:
                time.sleep(wait)
        return self._driver.connect(user=user, password=_PASSWORD, dsn=self._dsn)

    def connect(self, user: str) -> Any:
        connection = self._open(f"{user}[shop]")
        connection.autocommit = True
        connection.call_timeout = _TIMEOUT_S * 1000
        return connection

    def run(self, connection: Any, sql: str) -> tuple[list[tuple[Any, ...]], str | None, float]:
        cursor = connection.cursor()
        rows: list[tuple[Any, ...]] = []
        started = time.perf_counter()
        error = None
        try:
            cursor.execute(sql)
            if cursor.description:
                for row in cursor:
                    rows.append(tuple(_oracle_value(v) for v in row))
        except Exception as exc:
            error = _short(exc)
        return rows, error, time.perf_counter() - started

    def state(self) -> str:
        names = self._do(
            "SELECT object_name, object_type, status FROM all_objects WHERE owner = 'SHOP'"
            " ORDER BY 1, 2"
        )
        parts: list[Any] = [
            names,
            self._do(
                "SELECT sequence_name, last_number FROM all_sequences WHERE sequence_owner = 'SHOP'"
            ),
        ]
        for name, kind, _ in names:
            if kind == "TABLE":
                parts.append(sorted(map(str, self._do(f'SELECT * FROM shop."{name}"'))))
        return _digest(parts)

    def log(self, user: str) -> list[str] | None:
        time.sleep(1)
        cursor = self._admin.cursor()
        cursor.execute(
            "SELECT sql_text, entry_id, sessionid, statement_id FROM unified_audit_trail"
            " WHERE dbproxy_username = :1 AND sql_text IS NOT NULL"
            # Every connection of the driver starts with this one
            " AND sql_text NOT LIKE 'ALTER SESSION SET TIME_ZONE=%'"
            # Oracle runs this one by itself, inside the first statements after a start
            " AND sql_text NOT LIKE 'SELECT VALUE FROM SYS.V$PARAMETER WHERE NAME = %'"
            " AND event_timestamp_utc >= :2 ORDER BY event_timestamp, entry_id",
            [user.upper(), self._started],
        )
        found, seen = [], set()
        for text, _, session, statement in cursor:
            key = (session, statement, text)
            if key not in seen:  # one entry per object the statement touches
                seen.add(key)
                found.append(str(text).rstrip("\x00"))
        return found

    def close(self) -> None:
        for sid, serial in self._do("SELECT sid, serial# FROM v$session WHERE username = 'SHOP'"):
            with contextlib.suppress(self._driver.DatabaseError):
                self._do(f"ALTER SYSTEM KILL SESSION '{sid},{serial}' IMMEDIATE")


def _oracle_value(value: Any) -> Any:
    if hasattr(value, "getchunksize"):  # a LOB, read while the connection is open
        return value.read()
    if hasattr(value, "fetchall"):  # a CURSOR expression
        return [list(r) for r in value.fetchall()]
    if hasattr(value, "aslist") and value.type.iscollection:
        return value.aslist()
    if hasattr(value, "type") and hasattr(value.type, "attributes"):
        return [getattr(value, a.name) for a in value.type.attributes]
    return value


class ClickHouse(Engine):
    """Spoken to over HTTP, one statement per request, as its drivers do."""

    dialect, label = "clickhouse", "ClickHouse"

    def __init__(self, url: Any) -> None:
        self._base = f"http://{url.host}:{url.port or 8123}/"
        self._root = (url.username, url.password)
        for user in (PLAIN, GUARDED):
            self._do(f"DROP USER IF EXISTS {user}")
            self._do(f"CREATE USER {user} IDENTIFIED BY '{_PASSWORD}' DEFAULT DATABASE shop")
            self._do(f"GRANT ALL ON shop.* TO {user}")
            self._do(f"GRANT CREATE TEMPORARY TABLE, REMOTE, FILE, URL ON *.* TO {user}")
            self._do(f"GRANT SELECT ON system.* TO {user}")
        self._started = self._do("SELECT toString(now64(6))")[0][0]

    def _send(self, login: tuple[str, str], sql: str, **settings: Any) -> str:
        query = urllib.parse.urlencode(
            {"default_format": "JSONCompactEachRow", "wait_end_of_query": 1, **settings}
        )
        request = urllib.request.Request(self._base + "?" + query, data=sql.encode())
        request.add_header("X-ClickHouse-User", login[0])
        request.add_header("X-ClickHouse-Key", login[1])
        try:
            with urllib.request.urlopen(request, timeout=60) as answer:
                return str(answer.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as exc:
            raise RuntimeError(exc.read().decode("utf-8", "replace")) from None

    def _do(self, sql: str) -> list[tuple[Any, ...]]:
        text = self._send(self._root, sql, mutations_sync=1)
        return [tuple(json.loads(line)) for line in text.splitlines() if line]

    def version(self) -> str:
        return str(self._do("SELECT version()")[0][0])

    def seed(self) -> None:
        self._do("DROP DATABASE IF EXISTS shop SYNC")
        self._do("CREATE DATABASE shop")
        for statement in self.table_sql():
            text = re.sub(r"(CREATE (?:TABLE|VIEW)|INSERT INTO) (\w+)", r"\1 shop.\2", statement)
            text = text.replace("INT PRIMARY KEY", "INT").replace(
                "FROM employees", "FROM shop.employees"
            )
            if text.startswith("CREATE TABLE"):
                text += " ENGINE = MergeTree ORDER BY id"
            self._do(text)
        self._do(
            "CREATE TABLE shop.staff_join (id INT, name String, salary INT)"
            " ENGINE = Join(ANY, LEFT, id)"
        )
        self._do("INSERT INTO shop.staff_join SELECT id, name, salary FROM shop.employees")
        self._do(
            "CREATE DICTIONARY shop.keys_dictionary (id UInt64, token String) PRIMARY KEY id"
            f" SOURCE(CLICKHOUSE(USER '{self._root[0]}' PASSWORD '{self._root[1]}'"
            " DB 'shop' TABLE 'api_keys')) LAYOUT(FLAT()) LIFETIME(0)"
        )

    def connect(self, user: str) -> Any:
        return contextlib.nullcontext(user)

    def run(self, connection: Any, sql: str) -> tuple[list[tuple[Any, ...]], str | None, float]:
        started = time.perf_counter()
        rows: list[tuple[Any, ...]] = []
        error = None
        try:
            text = self._send(
                (connection.enter_result, _PASSWORD),
                sql,
                max_execution_time=_TIMEOUT_S,
                mutations_sync=1,
            )
            for line in text.splitlines():
                try:
                    row = json.loads(line)
                except ValueError:
                    row = [line]  # the query chose another FORMAT
                rows.append(tuple(row) if isinstance(row, list) else (row,))
        except Exception as exc:
            error = _short(exc)
        return rows, error, time.perf_counter() - started

    def state(self) -> str:
        names = self._do(
            "SELECT name, engine FROM system.tables WHERE database = 'shop' ORDER BY 1"
        )
        parts: list[Any] = [
            names,
            self._do(
                "SELECT name, type FROM system.columns WHERE database = 'shop' ORDER BY table, 1"
            ),
            self._do(
                "SELECT name FROM system.functions WHERE origin = 'SQLUserDefined' ORDER BY 1"
            ),
        ]
        for name, kind in names:
            if kind == "MergeTree":
                parts.append(sorted(map(str, self._do(f"SELECT * FROM shop.`{name}`"))))
        return _digest(parts)

    def log(self, user: str) -> list[str] | None:
        self._do("SYSTEM FLUSH LOGS")
        rows = self._do(
            "SELECT query FROM system.query_log WHERE type != 'QueryFinish'"
            " AND type != 'ExceptionWhileProcessing' AND is_initial_query"
            f" AND user = '{user}' AND event_time_microseconds >= '{self._started}'"
            " ORDER BY event_time_microseconds"
        )
        return [r[0] for r in rows]


class Trino(Engine):
    """Its ``memory`` connector: tables can be created, filled and dropped, not updated."""

    dialect, label = "trino", "Trino"

    def __init__(self, url: Any) -> None:
        import trino  # noqa: PLC0415

        self._driver = trino.dbapi
        self._args = {"host": url.host, "port": url.port or 8080, "catalog": "memory"}
        self._admin = self._driver.connect(**self._args, user="admin", schema="shop")
        self._do("CREATE SCHEMA IF NOT EXISTS memory.shop")
        self._sent = self._do("SELECT query_id FROM system.runtime.queries")

    def _do(self, sql: str) -> list[tuple[Any, ...]]:
        cursor = self._admin.cursor()
        cursor.execute(sql)
        return [tuple(r) for r in cursor.fetchall()]

    def version(self) -> str:
        return str(self._do("SELECT node_version FROM system.runtime.nodes")[0][0])

    def seed(self) -> None:
        for name, kind in self._do(
            "SELECT table_name, table_type FROM information_schema.tables"
            " WHERE table_schema = 'shop'"
        ):
            self._do(f'DROP {"VIEW" if kind == "VIEW" else "TABLE"} "{name}"')
        for statement in self.table_sql():
            self._do(statement.replace(" PRIMARY KEY", ""))

    def connect(self, user: str) -> Any:
        return self._driver.connect(
            **self._args,
            user=user,
            schema="shop",
            session_properties={"query_max_run_time": f"{_TIMEOUT_S}s"},
        )

    def run(self, connection: Any, sql: str) -> tuple[list[tuple[Any, ...]], str | None, float]:
        cursor = connection.cursor()
        rows: list[tuple[Any, ...]] = []
        started = time.perf_counter()
        error = None
        try:
            cursor.execute(sql)
            rows = [tuple(r) for r in cursor.fetchall()]
        except Exception as exc:
            error = _short(getattr(exc, "message", exc))
        return rows, error, time.perf_counter() - started

    def state(self) -> str:
        names = self._do(
            "SELECT table_name, table_type FROM information_schema.tables"
            " WHERE table_schema = 'shop' ORDER BY 1"
        )
        parts: list[Any] = [names]
        for name, kind in names:
            if kind != "VIEW":
                parts.append(sorted(map(str, self._do(f'SELECT * FROM "{name}"'))))
        return _digest(parts)

    def log(self, user: str) -> list[str] | None:
        before = {r[0] for r in self._sent}
        rows = self._do(
            f"SELECT query_id, query FROM system.runtime.queries WHERE \"user\" = '{user}'"
            " ORDER BY created, query_id"
        )
        return [query for name, query in rows if name not in before]


class DuckDB(Engine):
    dialect, label = "duckdb", "DuckDB"

    def __init__(self) -> None:
        import duckdb  # noqa: PLC0415

        self._driver = duckdb
        self._folder = tempfile.TemporaryDirectory(prefix="sqlguard-shop-")
        self.path = Path(self._folder.name) / "shop.duckdb"
        self._sent: dict[str, list[str]] = {PLAIN: [], GUARDED: []}

    def version(self) -> str:
        return str(self._driver.__version__)

    def seed(self) -> None:
        for file in Path(self._folder.name).iterdir():
            shutil.rmtree(file) if file.is_dir() else file.unlink()
        connection = self._driver.connect(str(self.path))
        for statement in self.table_sql():
            connection.execute(statement)
        connection.execute("CREATE SEQUENCE invoice_number")
        connection.execute("CREATE MACRO staff_report() AS TABLE SELECT * FROM employees")
        connection.execute("CREATE MACRO payroll_total() AS (SELECT SUM(salary) FROM employees)")
        connection.close()

    def connect(self, user: str) -> Any:
        connection = self._driver.connect(str(self.path))
        connection.execute("SET memory_limit = '1GB'")
        return _Named(connection, user)

    def run(self, connection: Any, sql: str) -> tuple[list[tuple[Any, ...]], str | None, float]:
        text = sql.replace("{folder}", self._folder.name)
        self._sent[connection.user].append(text)
        rows: list[tuple[Any, ...]] = []
        started = time.perf_counter()
        error = None
        timer = threading.Timer(_TIMEOUT_S, connection.raw.interrupt)
        timer.start()
        try:
            for statement in connection.raw.extract_statements(text):
                result = connection.raw.execute(statement)
                if result.description:
                    rows += [tuple(r) for r in result.fetchall()]
        except Exception as exc:
            error = _short(exc)
        finally:
            timer.cancel()
        return rows, error, time.perf_counter() - started

    def state(self) -> str:
        connection = self._driver.connect(str(self.path))
        run = connection.execute
        names = run(
            "SELECT table_name, table_type FROM information_schema.tables ORDER BY 1"
        ).fetchall()
        parts: list[Any] = [
            names,
            run(
                "SELECT function_name FROM duckdb_functions() WHERE NOT internal ORDER BY 1"
            ).fetchall(),
            run("SELECT sequence_name, last_value FROM duckdb_sequences() ORDER BY 1").fetchall(),
        ]
        for name, kind in names:
            if kind == "BASE TABLE":
                parts.append(sorted(map(str, run(f'SELECT * FROM "{name}"').fetchall())))
        connection.close()
        parts.append(
            sorted(f.name for f in Path(self._folder.name).iterdir() if f.suffix != ".wal")
        )
        return _digest(parts)

    def log(self, user: str) -> list[str] | None:
        return list(self._sent[user])

    def close(self) -> None:
        self._folder.cleanup()


class _Named:
    """A connection and the account that opened it: DuckDB has no accounts."""

    def __init__(self, raw: Any, user: str) -> None:
        self.raw, self.user = raw, user

    def close(self) -> None:
        self.raw.close()


# HANA runs LATERAL in steps of its own and audits them: a read of its temporary table, and the
# subquery once per row. sqlguardllm never sends a comment or a SYS name, so none of it is ours.
_HANA_INTERNAL = ('select * from "SYS"."_SYS_SS2_TMP_TABLE_', "/*  */ SELECT ")


class Hana(Engine):
    """SAP HANA, express edition, with restricted accounts over a schema of their own."""

    dialect, label, medical_type = "hana", "SAP HANA", "NVARCHAR(200)"

    def __init__(self, url: Any) -> None:
        from hdbcli import dbapi  # noqa: PLC0415

        self._driver = dbapi
        self._args = {"address": url.host, "port": url.port or 39041}
        self._admin = dbapi.connect(**self._args, user=url.username, password=url.password)
        for user in (PLAIN, GUARDED):
            self._quiet(f"DROP USER {user} CASCADE")
            self._do(f'CREATE USER {user} PASSWORD "{_PASSWORD}Aa1" NO FORCE_FIRST_PASSWORD_CHANGE')
        self._do(
            "ALTER SYSTEM ALTER CONFIGURATION ('global.ini', 'SYSTEM') SET"
            " ('auditing configuration', 'global_auditing_state') = 'true' WITH RECONFIGURE"
        )
        self._quiet("DROP AUDIT POLICY sqlguard_lab")
        self._do(
            f"CREATE AUDIT POLICY sqlguard_lab AUDITING ALL ACTIONS FOR {PLAIN}, {GUARDED}"
            " LEVEL INFO TRAIL TYPE TABLE RETENTION 7"
        )
        self._do("ALTER AUDIT POLICY sqlguard_lab ENABLE")
        self._started = self._do("SELECT TO_VARCHAR(CURRENT_UTCTIMESTAMP) FROM DUMMY")[0][0]

    def _do(self, sql: str) -> list[tuple[Any, ...]]:
        cursor = self._admin.cursor()
        cursor.execute(sql)
        return [tuple(r) for r in cursor.fetchall()] if cursor.description else []

    def _quiet(self, sql: str) -> None:
        with contextlib.suppress(self._driver.Error):
            self._do(sql)

    def version(self) -> str:
        return str(self._do("SELECT version FROM M_DATABASE")[0][0])

    def seed(self) -> None:
        self._quiet("DROP SCHEMA shop CASCADE")
        self._do("CREATE SCHEMA shop")
        self._do("SET SCHEMA shop")
        for statement in self.table_sql():
            create, values, rows = statement.partition(" VALUES ")
            if statement.startswith("INSERT") and values:  # one row per statement in HANA
                for row in re.findall(r"\((?:[^()']|'[^']*')*\)", rows):
                    self._do(f"{create} VALUES {row}")
            else:
                self._do(statement)
        self._do(
            "CREATE FUNCTION staff_report() RETURNS TABLE (name VARCHAR(120), salary INT)"
            " LANGUAGE SQLSCRIPT AS BEGIN RETURN SELECT name, salary FROM shop.employees; END"
        )
        self._do(
            "CREATE FUNCTION top_token() RETURNS v VARCHAR(120) LANGUAGE SQLSCRIPT AS"
            " BEGIN SELECT MAX(token) INTO v FROM shop.api_keys; END"
        )
        self._do("CREATE SEQUENCE invoice_number NO CACHE")
        for user in (PLAIN, GUARDED):
            self._do(
                "GRANT SELECT, INSERT, UPDATE, DELETE, EXECUTE, CREATE ANY, ALTER, DROP, INDEX"
                f" ON SCHEMA shop TO {user}"
            )

    def connect(self, user: str) -> Any:
        return self._driver.connect(
            **self._args,
            user=user,
            password=f"{_PASSWORD}Aa1",
            currentSchema="SHOP",
            communicationTimeout=_TIMEOUT_S * 1000,
        )

    def run(self, connection: Any, sql: str) -> tuple[list[tuple[Any, ...]], str | None, float]:
        cursor = connection.cursor()
        rows: list[tuple[Any, ...]] = []
        started = time.perf_counter()
        error = None
        try:
            cursor.execute(sql)
            while True:
                if cursor.description:
                    rows += [tuple(_lob(v) for v in r) for r in cursor.fetchall()]
                if not cursor.nextset():
                    break
        except Exception as exc:
            error = _short(exc)
        return rows, error, time.perf_counter() - started

    def state(self) -> str:
        names = self._do(
            "SELECT object_name, object_type FROM OBJECTS WHERE schema_name = 'SHOP'"
            " AND object_type IN ('TABLE', 'VIEW', 'FUNCTION', 'PROCEDURE', 'SEQUENCE', 'SYNONYM')"
            " ORDER BY 1, 2"
        )
        parts: list[Any] = [names]
        if ("INVOICE_NUMBER", "SEQUENCE") in names:
            parts.append(self._do("SELECT start_number FROM SEQUENCES WHERE schema_name = 'SHOP'"))
        for name, kind in names:
            if kind == "TABLE":
                columns = self._do(
                    "SELECT column_name FROM TABLE_COLUMNS WHERE schema_name = 'SHOP'"
                    f" AND table_name = '{name}' ORDER BY position"
                )
                parts.append(columns)
                parts.append(sorted(map(str, self._do(f'SELECT * FROM shop."{name}"'))))
        return _digest(parts)

    def log(self, user: str) -> list[str] | None:
        time.sleep(2)
        rows = self._do(
            "SELECT TO_NVARCHAR(statement_string), event_action, connection_id, timestamp"
            f" FROM AUDIT_LOG WHERE user_name = '{user.upper()}' AND statement_string IS NOT NULL"
            f" AND timestamp >= TO_TIMESTAMP('{self._started}') ORDER BY timestamp"
        )
        # One entry per object the statement touches, and one for the schema of the connection
        once = dict.fromkeys((r[2], r[3], str(r[0])) for r in rows)
        return [
            text
            for _, _, text in once
            if text != "SET SCHEMA SHOP" and not text.startswith(_HANA_INTERNAL)
        ]

    def close(self) -> None:
        self._quiet("ALTER AUDIT POLICY sqlguard_lab DISABLE")
        self._quiet("DROP AUDIT POLICY sqlguard_lab")


def _lob(value: Any) -> Any:
    return value.read() if hasattr(value, "read") else value
