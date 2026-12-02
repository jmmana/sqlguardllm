"""``sqlguardllm doctor``: can the database identity of a read-only agent change data?

Experimental: not covered by the 1.x stability guarantee (see STABILITY.md); it may change in a
minor release.

Connects as the agent and reads catalog and permission metadata only (PostgreSQL and SQL Server).
It never attempts a write: every statement it sends is a ``SELECT`` or a session ``SET``, which
:func:`_run_factory` enforces, and on PostgreSQL the transaction is read only. Output carries
identifiers (role, schema and object names) but never the connection string or a password; error
text is reduced to the exception type and passed through :func:`sqlguardllm.protect.scrub`.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Mapping
from dataclasses import asdict, dataclass, field
from typing import Any

from sqlguardllm.protect import scrub
from sqlguardllm.result import PolicyError

EXPERIMENTAL = (
    "Experimental: not covered by the 1.x stability guarantee (see STABILITY.md); "
    "it may change in a minor release."
)

WRITE = "write"
READ_ONLY = "read_only"
INCONCLUSIVE = "inconclusive"

VERDICT_WRITE = "confirmed_write_access"
VERDICT_NONE = "no_write_access_detected"
VERDICT_INCONCLUSIVE = "inconclusive"

_MAX_LISTED = 50
_MSSQL_WRITE = ("INSERT", "UPDATE", "DELETE", "ALTER", "CONTROL", "TAKE OWNERSHIP")
_MSSQL_MAX_OBJECTS = 1000

Runner = Callable[..., list[Mapping[str, Any]]]


class DoctorError(PolicyError):
    """The check could not run (bad URL, unsupported engine, connection failure)."""


@dataclass
class ObjectFinding:
    object: str
    kind: str
    status: str
    privileges: list[str] = field(default_factory=list)
    owner: str | None = None
    owned_by_identity: bool = False
    notes: list[str] = field(default_factory=list)


@dataclass
class Report:
    engine: str
    identity: str
    database: str
    schemas: list[str]
    objects_inspected: int
    verdict: str
    objects: list[ObjectFinding]
    elevated: list[str]
    inconclusive: list[str]
    limits: list[str]
    remediation: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def render(self) -> str:
        lines = [
            f"sqlguardllm doctor ({self.engine}). {EXPERIMENTAL}",
            f"Identity: {self.identity}  Database: {self.database}",
            f"Checked scope: {', '.join(self.schemas) or '(no schema)'}; "
            f"{self.objects_inspected} table(s) and view(s) inspected",
        ]
        if self.verdict == VERDICT_WRITE:
            lines.append("Verdict: CONFIRMED WRITE ACCESS. This identity can change data.")
        elif self.verdict == VERDICT_INCONCLUSIVE:
            lines.append("Verdict: INCONCLUSIVE. No write access confirmed, but see the reasons.")
        else:
            lines.append("Verdict: no write access detected in the inspected scope.")
        writable = [o for o in self.objects if o.status == WRITE]
        unsure = [o for o in self.objects if o.status == INCONCLUSIVE]
        for title, group in (("Write privileges", writable), ("Inconclusive objects", unsure)):
            if group:
                lines.append(f"{title} ({len(group)}):")
                for item in group[:_MAX_LISTED]:
                    extra = f" [{'; '.join(item.notes)}]" if item.notes else ""
                    privs = ", ".join(item.privileges)
                    lines.append(f"  {item.object} ({item.kind}): {privs}{extra}")
                if len(group) > _MAX_LISTED:
                    lines.append(f"  ... and {len(group) - _MAX_LISTED} more (use --format json)")
        if self.elevated:
            lines.append("Elevated privileges:")
            lines.extend(f"  {item}" for item in self.elevated)
        if self.inconclusive:
            lines.append("Inconclusive because:")
            lines.extend(f"  {item}" for item in self.inconclusive)
        lines.append("What this check cannot see:")
        lines.extend(f"  {item}" for item in self.limits)
        if self.verdict != VERDICT_NONE:
            lines.append("Remediation example:")
            lines.extend(f"  {item}" for item in self.remediation)
        return "\n".join(lines)


_SAFE = re.compile(r"\s*(SELECT|SET)\b", re.IGNORECASE)


def _run_factory(conn: Any, text: Callable[[str], Any]) -> Runner:
    def run(sql: str, **params: Any) -> list[Mapping[str, Any]]:
        # Defence in depth: this module must never send anything but a read or a session SET.
        if not _SAFE.match(sql) or ";" in sql:
            raise DoctorError("internal error: refusing a statement that is not a read")
        result = conn.execute(text(sql), params)
        return [dict(row._mapping) for row in result] if result.returns_rows else []

    return run


def _scoped(schemas: Collection[str] | None, name: str) -> bool:
    return not schemas or name in schemas


_PG_KINDS = {
    "r": "table",
    "p": "partitioned table",
    "v": "view",
    "m": "materialized view",
    "f": "foreign table",
}
_PG_ELEVATED = (
    ("rolsuper", "SUPERUSER (bypasses every privilege check)"),
    ("rolcreaterole", "CREATEROLE (can create roles and grant itself access)"),
    ("rolcreatedb", "CREATEDB"),
    ("rolbypassrls", "BYPASSRLS (ignores row-level security)"),
    ("rolreplication", "REPLICATION"),
    ("db_create", "CREATE on the database (can create schemas)"),
)


def inspect_postgres(run: Runner, schemas: Collection[str] | None = None) -> Report:
    """Effective privileges on PostgreSQL, from ``has_*_privilege`` (inheritance included)."""
    ident = run(
        "SELECT current_user AS u, current_database() AS db, r.rolsuper, r.rolcreaterole, "
        "r.rolcreatedb, r.rolbypassrls, r.rolreplication, "
        "has_database_privilege(current_database(), 'CREATE') AS db_create "
        "FROM pg_roles r WHERE r.rolname = current_user"
    )
    if not ident:
        raise DoctorError("cannot read the current role from pg_roles")
    who = ident[0]
    elevated = [text for column, text in _PG_ELEVATED if who[column]]
    for row in run(
        "SELECT r.rolname FROM pg_roles r WHERE r.rolname IN ('pg_write_all_data', "
        "'pg_execute_server_program', 'pg_write_server_files', 'pg_read_server_files') "
        "AND pg_has_role(current_user, r.oid, 'USAGE') ORDER BY 1"
    ):
        elevated.append(f"member of {row['rolname']} (directly or through inheritance)")

    inconclusive: list[str] = []
    schema_rows = run(
        "SELECT n.nspname, has_schema_privilege(n.oid, 'USAGE') AS usage, "
        "has_schema_privilege(n.oid, 'CREATE') AS can_create FROM pg_namespace n "
        "WHERE left(n.nspname, 3) <> 'pg_' AND n.nspname <> 'information_schema' ORDER BY 1"
    )
    in_scope = [r for r in schema_rows if _scoped(schemas, r["nspname"])]
    for name in schemas or ():
        if not any(r["nspname"] == name for r in schema_rows):
            inconclusive.append(f"schema {name!r} not found or not visible to this identity")
    for row in in_scope:
        if row["can_create"]:
            elevated.append(f"CREATE on schema {row['nspname']} (can create objects there)")

    findings: list[ObjectFinding] = []
    for row in run(
        "SELECT n.nspname, c.relname, c.relkind, pg_get_userbyid(c.relowner) AS owner, "
        "pg_has_role(current_user, c.relowner, 'USAGE') AS is_owner, "
        "has_table_privilege(c.oid, 'INSERT') AS i, has_table_privilege(c.oid, 'UPDATE') AS u, "
        "has_table_privilege(c.oid, 'DELETE') AS d, has_table_privilege(c.oid, 'TRUNCATE') AS t, "
        "has_any_column_privilege(c.oid, 'INSERT') AS ci, "
        "has_any_column_privilege(c.oid, 'UPDATE') AS cu, c.relrowsecurity AS rls "
        "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f') AND left(n.nspname, 3) <> 'pg_' "
        "AND n.nspname <> 'information_schema' ORDER BY 1, 2"
    ):
        if not _scoped(schemas, row["nspname"]):
            continue
        flags = (("INSERT", "i"), ("UPDATE", "u"), ("DELETE", "d"), ("TRUNCATE", "t"))
        privs = [name for name, key in flags if row[key]]
        if row["ci"] and not row["i"]:
            privs.append("INSERT (some columns)")
        if row["cu"] and not row["u"]:
            privs.append("UPDATE (some columns)")
        notes: list[str] = []
        status = WRITE if privs else READ_ONLY
        if privs and row["relkind"] == "f":
            status = INCONCLUSIVE
            notes.append("foreign table: the remote server decides whether the write succeeds")
        if privs and row["rls"]:
            notes.append("row-level security is on: policies may limit which rows")
        findings.append(
            ObjectFinding(
                object=f"{row['nspname']}.{row['relname']}",
                kind=_PG_KINDS[row["relkind"]],
                status=status,
                privileges=privs,
                owner=row["owner"],
                owned_by_identity=bool(row["is_owner"]),
                notes=notes,
            )
        )
    limits = [
        "Only tables, views, materialized views and foreign tables; not sequences, functions "
        "or procedures.",
        "SECURITY DEFINER functions and triggers can write on behalf of their owner; they are "
        "not analysed.",
        "Default privileges for objects created later, and other databases of the cluster, are "
        "not inspected.",
        "Reflects the privileges now; SET ROLE to a role this identity may assume is not "
        "simulated.",
        "No write is ever attempted: this is catalog metadata, not proof that a statement "
        "would succeed.",
    ]
    return _finish(
        "postgresql",
        str(who["u"]),
        str(who["db"]),
        sorted({r["nspname"] for r in in_scope}),
        findings,
        elevated,
        inconclusive,
        limits,
        _PG_REMEDIATION,
    )


_MSSQL_ELEVATED = (
    ("sysadmin", "server role sysadmin (can do anything)"),
    ("secadmin", "server role securityadmin (can grant itself access)"),
    ("serveradmin", "server role serveradmin"),
    ("bulkadmin", "server role bulkadmin"),
    ("db_owner", "database role db_owner (full control of this database)"),
    ("db_datawriter", "database role db_datawriter (INSERT, UPDATE, DELETE on everything)"),
    ("db_ddladmin", "database role db_ddladmin (can alter any object)"),
    ("db_secadmin", "database role db_securityadmin (can grant itself access)"),
)


def inspect_mssql(run: Runner, schemas: Collection[str] | None = None) -> Report:
    """Effective privileges on SQL Server, from ``sys.fn_my_permissions`` (roles included)."""
    ident = run(
        "SELECT SUSER_SNAME() AS login_name, USER_NAME() AS user_name, DB_NAME() AS db, "
        "IS_SRVROLEMEMBER('sysadmin') AS sysadmin, IS_SRVROLEMEMBER('securityadmin') AS secadmin, "
        "IS_SRVROLEMEMBER('serveradmin') AS serveradmin, "
        "IS_SRVROLEMEMBER('bulkadmin') AS bulkadmin, "
        "IS_MEMBER('db_owner') AS db_owner, IS_MEMBER('db_datawriter') AS db_datawriter, "
        "IS_MEMBER('db_ddladmin') AS db_ddladmin, IS_MEMBER('db_securityadmin') AS db_secadmin"
    )
    who: Mapping[str, Any] = ident[0] if ident else {}
    elevated = [text for column, text in _MSSQL_ELEVATED if who.get(column) == 1]
    inconclusive: list[str] = []
    if who.get("db_owner") is None:
        inconclusive.append("role membership could not be determined (IS_MEMBER returned NULL)")
    rows = run(
        "SELECT s.name AS schema_name, o.name AS object_name, o.type AS kind, "
        "USER_NAME(COALESCE(o.principal_id, s.principal_id)) AS owner "
        "FROM sys.objects o JOIN sys.schemas s ON s.schema_id = o.schema_id "
        "WHERE o.type IN ('U', 'V') AND o.is_ms_shipped = 0 ORDER BY 1, 2"
    )
    me = str(who.get("user_name"))
    seen = sorted({r["schema_name"] for r in rows})
    for name in schemas or ():
        if name not in seen:
            inconclusive.append(f"schema {name!r} has no object visible to this identity")
    findings: list[ObjectFinding] = []
    scoped = [r for r in rows if _scoped(schemas, r["schema_name"])]
    if len(scoped) > _MSSQL_MAX_OBJECTS:
        total = len(scoped)
        inconclusive.append(f"only the first {_MSSQL_MAX_OBJECTS} of {total} objects were checked")
        scoped = scoped[:_MSSQL_MAX_OBJECTS]
    for row in scoped:
        schema_part = str(row["schema_name"]).replace("]", "]]")
        object_part = str(row["object_name"]).replace("]", "]]")
        full = f"[{schema_part}].[{object_part}]"
        name = f"{row['schema_name']}.{row['object_name']}"
        kind = "table" if str(row["kind"]).strip() == "U" else "view"
        try:
            perms = run(
                "SELECT permission_name, subentity_name FROM sys.fn_my_permissions(:obj, 'OBJECT')",
                obj=full,
            )
        except Exception as exc:  # one object failing must not hide the others
            note = f"permissions unreadable: {type(exc).__name__}"
            findings.append(
                ObjectFinding(name, kind, INCONCLUSIVE, [], row["owner"], False, [note])
            )
            inconclusive.append(f"permissions of {name} could not be read")
            continue
        privs: list[str] = []
        for perm in perms:
            pname = str(perm["permission_name"])
            if pname in _MSSQL_WRITE:
                col = str(perm["subentity_name"] or "")
                label = f"{pname} (column {col})" if col else pname
                if label not in privs:
                    privs.append(label)
        status = WRITE if privs else READ_ONLY
        findings.append(ObjectFinding(name, kind, status, privs, row["owner"], row["owner"] == me))
    limits = [
        "Only tables and views; not procedures, functions, synonyms or CLR objects. EXECUTE on "
        "a procedure can write.",
        "SQL Server hides objects the identity has no permission on, so such an object is not "
        "listed.",
        "IMPERSONATE, EXECUTE AS and ownership chaining through procedures or views are not "
        "simulated.",
        "Only the current database is inspected, and SQL Server has no read-only session: "
        "only SELECT is sent.",
        "No write is ever attempted: this is permission metadata, not proof that a statement "
        "would succeed.",
    ]
    return _finish(
        "sqlserver",
        str(who.get("login_name")),
        str(who.get("db")),
        [s for s in seen if _scoped(schemas, s)],
        findings,
        elevated,
        inconclusive,
        limits,
        _MSSQL_REMEDIATION,
    )


_PG_REMEDIATION = [
    "REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON ALL TABLES IN SCHEMA public FROM agent_ro;",
    "REVOKE agent_writers FROM agent_ro;  -- a role that carries the inherited write access",
    "ALTER ROLE agent_ro NOSUPERUSER NOCREATEROLE NOBYPASSRLS;",
    "ALTER ROLE agent_ro SET default_transaction_read_only = on;",
]
_MSSQL_REMEDIATION = [
    "ALTER ROLE db_datawriter DROP MEMBER [agent_ro];",
    "DENY INSERT, UPDATE, DELETE, ALTER ON SCHEMA::dbo TO [agent_ro];",
    "GRANT SELECT ON SCHEMA::dbo TO [agent_ro];",
]


def _finish(  # noqa: PLR0917
    engine: str,
    identity: str,
    database: str,
    schemas: list[str],
    findings: list[ObjectFinding],
    elevated: list[str],
    inconclusive: list[str],
    limits: list[str],
    remediation: list[str],
) -> Report:
    if not findings:
        inconclusive.append("no table or view was visible in the requested scope")
    if any(f.status == INCONCLUSIVE for f in findings):
        inconclusive.append(
            "some objects have write privileges whose effect depends on something not visible here"
        )
    if any(f.status == WRITE for f in findings):
        verdict = VERDICT_WRITE
    elif inconclusive:
        verdict = VERDICT_INCONCLUSIVE
    else:
        verdict = VERDICT_NONE
    return Report(
        engine,
        identity,
        database,
        schemas,
        len(findings),
        verdict,
        findings,
        elevated,
        inconclusive,
        limits,
        remediation,
    )


def run_doctor(url: str, *, schemas: Collection[str] | None = None, timeout: int = 10) -> Report:
    """Connect with ``url`` and report the effective write privileges of that identity."""
    try:
        from sqlalchemy import create_engine, text  # noqa: PLC0415
        from sqlalchemy.engine import make_url  # noqa: PLC0415
        from sqlalchemy.exc import SQLAlchemyError  # noqa: PLC0415
    except ImportError as exc:  # pragma: no cover - depends on the environment
        raise DoctorError('doctor needs: pip install "sqlguardllm[db]"') from exc
    secrets: set[str] = {url}
    try:
        parsed = make_url(url)
    except (SQLAlchemyError, ValueError):
        raise DoctorError("the database URL is not valid") from None
    if parsed.password:
        secrets.add(str(parsed.password))
    backend = parsed.get_backend_name()
    if backend not in ("postgresql", "mssql"):
        raise DoctorError(f"unsupported engine {backend!r}: doctor supports postgresql and mssql")
    seconds = max(1, int(timeout))
    connect_args: dict[str, Any] = {}
    driver = parsed.get_driver_name()
    if backend == "postgresql":
        connect_args["connect_timeout"] = seconds
    elif driver == "pymssql":
        connect_args["login_timeout"] = seconds
    elif driver == "pyodbc":
        connect_args["timeout"] = seconds
    try:
        engine = create_engine(parsed, connect_args=connect_args)
    except (SQLAlchemyError, ImportError, ValueError) as exc:
        message = scrub(f"cannot open the database: {type(exc).__name__}", secrets)
        raise DoctorError(message) from None
    try:
        with engine.connect() as conn:
            run = _run_factory(conn, text)
            if backend == "postgresql":
                run("SET TRANSACTION READ ONLY")
                run(f"SET LOCAL statement_timeout = {seconds * 1000}")
                return inspect_postgres(run, schemas)
            run(f"SET LOCK_TIMEOUT {seconds * 1000}")
            return inspect_mssql(run, schemas)
    except DoctorError:
        raise
    except Exception as exc:
        # The driver message can carry the host or the password: keep only the type.
        message = scrub(f"cannot inspect the database: {type(exc).__name__}", secrets)
        raise DoctorError(message) from None
    finally:
        engine.dispose()
