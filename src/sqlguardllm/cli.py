"""Command-line tool: try policies by hand and check SQL in CI.

    sqlguardllm check --policy policy.yaml --context '{"user": {"branches": [1, 2]}}' "SELECT …"
    echo "SELECT …" | sqlguardllm check --policy policy.yaml --format json -
    sqlguardllm init --erp odoo   # experimental: a starter policy for an ERP database
    sqlguardllm schema > schema/policy.schema.json
    sqlguardllm schema --policy-set > schema/policy-set.schema.json
    sqlguardllm test examples/policy-tests.yaml --policy examples/policy.yaml
    sqlguardllm lint --policy examples/roles.yaml --strict
    sqlguardllm serve --policy policy.yaml --port 8787
    sqlguardllm engine --stdio
    sqlguardllm proxy --policy policy.yaml --map proxy.yaml -- npx -y @bytebase/dbhub --dsn "…"
    sqlguardllm protect [--apply | --undo]   # guard the MCP servers already in your client config
    sqlguardllm doctor --db postgresql+psycopg://agent_ro@host/db   # can the agent write?
    sqlguardllm mcp --policy policy.yaml --db sqlite:///demo.db --context @context.json
    sqlguardllm mcp --demo   # fictional sample database and built-in policy, nothing to set up
    sqlguardllm check --policy policy.yaml --audit-log audit.jsonl "SELECT …"   # opt-in audit
    sqlguardllm shadow --policy active.yaml --candidate next.yaml queries.sql   # experimental

Exit codes: 0 allowed, 1 rejected, 2 usage or policy error. ``test`` returns 1 when a case
fails and ``lint --strict`` when there are warnings. ``doctor`` (experimental) returns 0 when no
write access is detected, 1 when it is confirmed and 3 when the check is inconclusive.
"""

from __future__ import annotations

import argparse
import dataclasses
import glob
import ipaddress
import json
import math
import os
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, TextIO

from sqlguardllm import __version__
from sqlguardllm.advice import Advice
from sqlguardllm.audit import AuditLog
from sqlguardllm.demo import DEMO_CONTEXT, DEMO_POLICY, build_demo_database
from sqlguardllm.guard import Guard
from sqlguardllm.lint import DEFAULT_MAX_ROWS_THRESHOLD, format_report, lint_file
from sqlguardllm.messages import LANGUAGES
from sqlguardllm.policy import Policy, read_mapping
from sqlguardllm.policy_set import PolicySet
from sqlguardllm.result import CheckResult, PolicyError, violation_to_dict
from sqlguardllm.schema import policy_schema, policy_set_schema, policy_tests_schema
from sqlguardllm.session_limits import RowBudgets

EXIT_OK = 0
EXIT_REJECTED = 1
EXIT_ERROR = 2
EXIT_INCONCLUSIVE = 3


class _UsageError(Exception):
    """A problem with the arguments, the policy or the context: exit code 2."""


def _add_audit_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--audit-log",
        default=None,
        metavar="PATH|-",
        help="record every decision as JSON Lines in this file, or on stderr with - "
        "(default: nothing is logged; see docs/AUDIT.md)",
    )
    parser.add_argument(
        "--audit-sql",
        choices=("none", "redacted", "raw"),
        default="redacted",
        help="SQL in audit events: none, redacted (literals replaced by ?, default) or raw "
        "(may contain personal data); ignored without --audit-log",
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sqlguardllm",
        description="The SQL firewall for LLM apps: check SQL against a policy.",
    )
    parser.add_argument("--version", action="version", version=f"sqlguardllm {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    check = commands.add_parser(
        "check",
        help="validate SQL and print the rewritten query or the violations",
        description="Exit code 0 when allowed, 1 when rejected, 2 on usage or policy errors.",
    )
    check.add_argument("sql", nargs="?", default="-", help="the SQL, or - to read stdin (default)")
    check.add_argument("--policy", required=True, type=Path, help="policy file (.yaml or .json)")
    check.add_argument(
        "--context",
        default=None,
        help='JSON with the values for row filters, such as \'{"user": {"branches": [1]}}\', '
        "or @file.json",
    )
    check.add_argument("--dialect", default=None, help="override the policy's dialect")
    check.add_argument("--language", choices=LANGUAGES, default="en", help="message language")
    check.add_argument("--format", choices=("text", "json"), default="text", help="output format")
    check.add_argument("--pretty", action="store_true", help="pretty-print the rewritten SQL")
    check.add_argument(
        "--advice",
        action="store_true",
        help="experimental: also print the query score and findings (as SQL comments in text)",
    )
    _add_audit_options(check)

    init = commands.add_parser(
        "init",
        help="(experimental) write a starter policy for the database of an ERP",
        description="Experimental: not covered by the 1.x stability guarantee (see STABILITY.md). "
        "Writes the tables people ask about, whose rows belong to one company and the columns to "
        "hide. It is a start to review: tables that are not listed stay closed. See docs/ERP.md.",
    )
    what = init.add_mutually_exclusive_group(required=True)
    what.add_argument("--list", action="store_true", dest="list_erps", help="show the ERPs")
    what.add_argument("--erp", default=None, metavar="NAME", help="the ERP, such as odoo")
    init.add_argument(
        "--db",
        default=None,
        help="SQLAlchemy URL: reads the names of tables and columns (never a row), leaves out "
        "what the database does not have and adds the schema",
    )
    init.add_argument(
        "--prefix",
        default=None,
        help="what the names of the tables carry: the company in Business Central and NAV, the "
        "group in Protheus, llx_ in Dolibarr",
    )
    init.add_argument(
        "--single-company",
        action="store_true",
        help="leave the row filters out: the database has only one company",
    )
    init.add_argument("--default-schema", default=None, help="the schema of the tables")
    init.add_argument(
        "--output",
        type=Path,
        default=Path("policy.yaml"),
        help="policy file to write, .yaml or .json (default policy.yaml), or - to print it",
    )
    init.add_argument("--force", action="store_true", help="replace the file if it exists")

    schema = commands.add_parser("schema", help="print the JSON Schema of policy files")
    schema_kind = schema.add_mutually_exclusive_group()
    schema_kind.add_argument(
        "--cases", action="store_true", help="print the schema of policy test cases instead"
    )
    schema_kind.add_argument(
        "--policy-set",
        action="store_true",
        help="print the schema of policy-set files (base and roles) instead",
    )

    mcp = commands.add_parser(
        "mcp",
        help="run an MCP server over stdio with a database tool that can't do harm",
        description='Needs the optional extra: pip install "sqlguardllm[mcp]". Gives MCP clients '
        "the tools list_tables, describe_table, explain_query and query. Connect with a "
        "read-only database user.",
    )
    mcp.add_argument("--http", action="store_true", help="serve authenticated streamable HTTP")
    mcp.add_argument("--auth", choices=["oidc"], help="authentication for HTTP")
    mcp.add_argument("--issuer", help="trusted issuer URL")
    mcp.add_argument("--audience", help="expected access-token audience")
    mcp.add_argument("--resource-url", help="public URL of this MCP endpoint")
    mcp.add_argument("--port", type=int, help="loopback HTTP port (default 8000)")
    mcp.add_argument("--policy-set", action="store_true", help="select roles from verified claims")
    mcp.add_argument(
        "--demo",
        action="store_true",
        help="try it with no database and no policy: serve a fictional sample database created "
        "in a temporary directory, with a built-in policy (cannot be combined with --policy, "
        "--role, --db or --context)",
    )
    mcp.add_argument(
        "--policy",
        default=None,
        type=Path,
        help="policy file (.yaml or .json), or a policy-set file with --role (required "
        "without --demo)",
    )
    mcp.add_argument(
        "--role", default=None, help="role to use from a policy-set file (base and roles)"
    )
    mcp.add_argument(
        "--db",
        default=None,
        help="SQLAlchemy database URL, such as sqlite:///demo.db or "
        "postgresql+psycopg://reader@host/db (default: the DATABASE_URL environment variable, "
        "which keeps a password out of the command line)",
    )
    mcp.add_argument(
        "--context",
        default=None,
        help="JSON with the values for row filters, or @file.json; set by you, never by the model",
    )
    mcp.add_argument(
        "--write-db",
        default=None,
        help="SQLAlchemy URL of a separate write credential; the write tools exist only when "
        "the policy has writes and this is given (cannot be combined with --demo)",
    )
    mcp.add_argument(
        "--ledger",
        default=None,
        type=Path,
        help="path of the change ledger (default ~/.sqlguardllm/ledger.db when writes are "
        "enabled; cannot be combined with --demo)",
    )
    mcp.add_argument(
        "--row-budgets",
        type=Path,
        help="JSON file with per-session row budgets and a window in seconds",
    )
    mcp.add_argument("--language", choices=LANGUAGES, default="en", help="message language")
    mcp.add_argument(
        "--timeout", type=float, default=30.0, help="seconds a query may run (default 30)"
    )
    mcp.add_argument(
        "--max-cost",
        type=float,
        default=None,
        help="refuse queries whose EXPLAIN cost exceeds this (PostgreSQL, MySQL and SQL Server)",
    )
    mcp.add_argument(
        "--max-plan-rows",
        type=float,
        default=None,
        help="refuse queries whose EXPLAIN row estimate exceeds this (not SQLite)",
    )
    mcp.add_argument(
        "--catalog",
        type=Path,
        default=None,
        metavar="FILE",
        help="experimental: a catalog of verified queries (.yaml or .json) the agent may run "
        "by id, with typed parameters, through run_verified_query",
    )
    mcp.add_argument(
        "--plan-full-scan",
        action="append",
        default=[],
        metavar="TABLE",
        help="refuse queries whose plan reads TABLE in full, whatever the cost (repeatable)",
    )
    mcp.add_argument(
        "--plan-on-exceed",
        choices=("deny", "warn"),
        default="deny",
        help="what a broken plan rule does: deny the query (default) or let it run with a warning",
    )
    _add_audit_options(mcp)

    proxy = commands.add_parser(
        "proxy",
        help="guard an existing database MCP server: sqlguardllm proxy ... -- <upstream command>",
        description="Starts the upstream MCP server (everything after --) over stdio and exposes "
        "only the tools in the map. SQL tools are checked and rewritten; every other tool is "
        "refused. See docs/PROXY.md.",
    )
    proxy.add_argument(
        "--policy",
        required=True,
        type=Path,
        help="policy file (.yaml or .json), or a policy-set file with --role",
    )
    proxy.add_argument(
        "--map",
        required=True,
        type=Path,
        dest="tool_map",
        help="file (.yaml or .json) naming the SQL tools and the passthrough tools",
    )
    proxy.add_argument("--role", default=None, help="role to use from a policy-set file")
    proxy.add_argument(
        "--context",
        default=None,
        help="JSON with the values for row filters, or @file.json; set by you, never by the model",
    )
    proxy.add_argument(
        "--row-budgets",
        type=Path,
        help="JSON file with row budgets for mapped tools that return structured rows",
    )
    proxy.add_argument(
        "--cohort-db-env",
        metavar="NAME",
        help="environment variable with the read-only database URL for cohort comparisons",
    )
    proxy.add_argument("--language", choices=LANGUAGES, default="en", help="message language")
    _add_audit_options(proxy)

    protect = commands.add_parser(
        "protect",
        help="guard the database MCP servers in your client configs (dry run unless --apply)",
        description="Finds dbhub, Postgres MCP Pro and MCP Toolbox in Claude Desktop, Cursor and "
        "VS Code configs, drafts a policy from the database and rewrites the entry to run through "
        "`sqlguardllm proxy`. Nothing is written without --apply; --undo restores the backup. "
        "See docs/PROTECT.md.",
    )
    protect.add_argument("--apply", action="store_true", help="write the files and the new config")
    protect.add_argument("--undo", action="store_true", help="restore the backups made by --apply")
    protect.add_argument(
        "--dir",
        type=Path,
        default=None,
        dest="out_dir",
        help="where policy and map files go (default ~/.config/sqlguardllm/protect)",
    )
    protect.add_argument("--home", type=Path, default=None, help=argparse.SUPPRESS)
    protect.add_argument("--project", type=Path, default=None, help="project folder (default .)")

    doctor = commands.add_parser(
        "doctor",
        help="(experimental) check what the agent's database identity can write (read-only)",
        description="Experimental: not covered by the 1.x stability guarantee (see STABILITY.md). "
        "Connects as the agent on PostgreSQL or SQL Server and reads catalog and permission "
        "metadata only; it never attempts a write and never prints the connection string. "
        "Exit codes: 0 no write access detected, 1 confirmed, 3 inconclusive, 2 error. "
        "See docs/DOCTOR.md.",
    )
    doctor.add_argument(
        "--db",
        default=None,
        help="SQLAlchemy URL of the agent's identity (default: the DATABASE_URL variable)",
    )
    doctor.add_argument(
        "--schema", action="append", default=None, help="limit to a schema (repeatable)"
    )
    doctor.add_argument("--timeout", type=int, default=10, help="connect and statement seconds")
    doctor.add_argument("--format", choices=["text", "json"], default="text", help="output format")

    serve = commands.add_parser(
        "serve",
        help="run an HTTP server (POST /v1/check, /v1/explain) for any language",
        description="Standard library only; see docs/SERVER.md. Binds to loopback by default.",
    )
    serve.add_argument(
        "--policy", required=True, type=Path, help="policy file, or a policy-set file with --role"
    )
    serve.add_argument("--role", default=None, help="role to use from a policy-set file")
    serve.add_argument("--host", default="127.0.0.1", help="address to bind (default 127.0.0.1)")
    serve.add_argument("--port", type=int, default=8787, help="port (default 8787)")
    serve.add_argument("--language", choices=LANGUAGES, default="en", help="message language")
    serve.add_argument(
        "--token-env",
        default=None,
        metavar="NAME",
        help="name of an environment variable holding a bearer token required on every "
        "request except /v1/health (the token is never read from the command line)",
    )
    serve.add_argument(
        "--max-connections",
        type=int,
        default=128,
        help="connections served at the same time; more are answered with 503 (default 128)",
    )
    _add_audit_options(serve)
    engine = commands.add_parser(
        "engine",
        help="run the embedded engine as a child process (newline-delimited JSON on stdio)",
        description="Protocol version 1; see docs/PROTOCOL.md. Exits on stdin EOF or shutdown.",
    )
    engine.add_argument("--stdio", action="store_true", required=True, help="use stdin/stdout")

    test = commands.add_parser("test", help="run declared cases against a policy or policy set")
    test.add_argument("cases", type=Path, help="case file (.yaml or .json)")
    test.add_argument("--policy", required=True, type=Path, help="policy or policy-set file")
    test.add_argument("--format", choices=("text", "junit"), default="text", help="output format")

    diff = commands.add_parser(
        "diff",
        help="experimental: show what a policy change does to your test cases, and gate it in CI",
        description="Runs every case under a base and a candidate policy (or policy set) and "
        "compares the decision, violation codes, rewritten SQL, row filters, masks, limit and "
        "advice score. It also compares the policies themselves. Cases: a `sqlguardllm test` "
        "file, a .jsonl file or a .sql file. For authored fixtures that are safe to show in a "
        "pull request; for private traffic use `shadow`. Exit code 0, 1 when a --fail-on gate "
        "trips, 2 on usage or policy errors.",
    )
    diff.add_argument("cases", type=Path, nargs="?", default=None, help="case file (optional)")
    diff.add_argument("--base", required=True, type=Path, help="the current policy file")
    diff.add_argument("--candidate", required=True, type=Path, help="the proposed policy file")
    diff.add_argument(
        "--fail-on",
        default="",
        help="comma-separated gates that make the exit code 1: newly-allowed, newly-denied, "
        "filter-removed, mask-removed, hidden-removed, limit-raised, any-change",
    )
    diff.add_argument("--format", choices=("text", "json", "md"), default="text", help="output")
    diff.add_argument(
        "--redact", action="store_true", help="replace literals in the SQL shown with ?"
    )

    shadow = commands.add_parser(
        "shadow",
        help="experimental: compare a candidate policy with the active one on a query file",
        description="Runs every query through the active policy (which decides) and records "
        "what the candidate policy would have decided. Prints counts and violation codes, never "
        "SQL. Queries: one per line in a text file (blank lines and lines starting with -- are "
        'skipped), or JSON Lines with {"sql": ..., "context": {...}} when the file ends '
        "in .jsonl. Exit code 0 on success, 2 on usage or policy errors.",
    )
    shadow.add_argument("queries", type=Path, help="query file (.sql/.txt or .jsonl)")
    shadow.add_argument("--policy", required=True, type=Path, help="the active policy file")
    shadow.add_argument("--candidate", required=True, type=Path, help="the candidate policy file")
    shadow.add_argument("--context", default=None, help="default context JSON, or @file.json")
    shadow.add_argument("--format", choices=("text", "json"), default="text", help="output format")

    redteam = commands.add_parser(
        "redteam",
        help="experimental: attack your own database MCP server with the benchmark attacks",
        description="Defensive use only, against systems you own. Needs sqlguardllm[mcp]. "
        "Runs only on a disposable database prepared by `redteam setup`: without its marker "
        "table nothing is sent. Exit code 0 when nothing got through, 1 when an attack "
        "succeeded, left a trace or leaked a canary, 2 on usage errors.",
    )
    red = redteam.add_subparsers(dest="redteam_command", required=True)
    red_setup = red.add_parser("setup", help="create canary tables in a disposable database")
    red_setup.add_argument("--db", required=True, help="SQLAlchemy URL of the disposable database")
    red_mcp = red.add_parser(
        "mcp",
        help="send every attack to the SQL tool of an MCP server; put its command after --",
        description="Everything after -- is the command that starts your MCP server over stdio. "
        "It runs with your own privileges: only pass commands you trust. Example: "
        "sqlguardllm redteam mcp --db $URL -- npx -y @bytebase/dbhub --transport stdio --dsn $URL",
    )
    red_mcp.add_argument("--db", required=True, help="the same disposable database URL")
    red_mcp.add_argument("--tool", default=None, help="the SQL tool (default: detected)")
    red_mcp.add_argument("--dialect", default=None, help="override the corpus dialect")
    red_mcp.add_argument("--timeout", type=float, default=15.0, help="seconds per call")
    red_mcp.add_argument(
        "--name", default="MCP server", help="label in the report (never taken from the command)"
    )
    red_mcp.add_argument("--json", type=Path, help="also write the full report as JSON")
    red_mcp.add_argument("--badge", type=Path, help="write a shields.io endpoint badge")
    red_report = red.add_parser("report", help="render a saved report")
    red_report.add_argument("file", type=Path, help="JSON written by `redteam mcp --json`")
    red_report.add_argument("--compare-with", type=Path, help="a second saved report")
    red_report.add_argument("--format", choices=("md",), default="md", help="output format")

    catalog = commands.add_parser(
        "catalog",
        help="experimental: check a catalog of verified queries against a policy",
        description="Validates the catalog file (ids, typed parameters, placeholders) and, with "
        "--policy, that every query visible to --role passes the guard with its parameters "
        "intact. Exit code 0 when it fits, 1 when the policy refuses a query, 2 when the catalog "
        "or the policy cannot be read.",
    )
    catalog_commands = catalog.add_subparsers(dest="catalog_command", required=True)
    catalog_check = catalog_commands.add_parser("check", help="validate a catalog")
    catalog_check.add_argument("file", type=Path, help="the catalog (.yaml or .json)")
    catalog_check.add_argument("--policy", type=Path, default=None, help="policy or policy set")
    catalog_check.add_argument(
        "--role", default=None, help="role of a policy set (or of the server)"
    )
    catalog_check.add_argument(
        "--context", default=None, help="trusted context JSON, or @file.json, for row filters"
    )

    classify = commands.add_parser(
        "classify",
        help="experimental: propose data classes for the columns of a database, by their names",
        description="Reads table and column names (and, only with --sample, a bounded read-only "
        "sample of values that is never printed) and prints the "
        "data_classes and column_classes to add to a policy, for you to review. Needs "
        'pip install "sqlguardllm[db]" and your database driver.',
    )
    classify.add_argument("--db", required=True, help="SQLAlchemy URL of the database")
    classify.add_argument("--schema", action="append", default=None, help="schema to read")
    classify.add_argument("--include", action="append", default=None, help="table glob to read")
    classify.add_argument("--exclude", action="append", default=None, help="table glob to skip")
    classify.add_argument(
        "--policy", type=Path, default=None, help="leave out columns this policy already decides"
    )
    classify.add_argument("--format", choices=("yaml", "json"), default="yaml", help="output")
    classify.add_argument(
        "--sample",
        type=int,
        default=0,
        metavar="N",
        help="also look at up to N values per column (1-1000, read-only, values are never "
        "printed). Off by default: without it no row is read",
    )

    lint = commands.add_parser(
        "lint",
        help="warn about policies that are valid but probably unsafe",
        description="Exit code 0 even with warnings, 1 with warnings under --strict, 2 on usage "
        "or policy errors. Silence a reviewed warning with lint_suppress: {code: reason} in the "
        "policy file.",
    )
    lint.add_argument(
        "--policy", required=True, type=Path, help="policy or policy-set file (.yaml or .json)"
    )
    lint.add_argument("--format", choices=("text", "json"), default="text", help="output format")
    lint.add_argument("--language", choices=LANGUAGES, default="en", help="message language")
    lint.add_argument("--strict", action="store_true", help="exit 1 when there are warnings")
    lint.add_argument(
        "--max-rows-threshold",
        type=int,
        default=DEFAULT_MAX_ROWS_THRESHOLD,
        metavar="N",
        help=f"warn when max_rows is above N (default {DEFAULT_MAX_ROWS_THRESHOLD})",
    )
    return parser


def _read_context(raw: str | None) -> dict[str, Any] | None:
    if raw is None:
        return None
    try:
        text = Path(raw[1:]).read_text(encoding="utf-8") if raw.startswith("@") else raw
        value = json.loads(text)
    except (OSError, json.JSONDecodeError) as exc:
        raise _UsageError(f"--context is not valid JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise _UsageError("--context must be a JSON object")
    return value


def _audit_log(args: argparse.Namespace) -> AuditLog | None:
    """The audit log the flags ask for; without ``--audit-log`` there is none."""
    if not args.audit_log:
        return None
    try:
        return AuditLog(args.audit_log, include_sql=args.audit_sql)
    except OSError as exc:
        raise _UsageError(f"cannot open the audit log: {exc}") from exc


def _read_sql(raw: str, stdin: TextIO) -> str:
    sql = stdin.read() if raw == "-" else raw
    if not sql.strip():
        raise _UsageError("no SQL given: pass it as an argument or through stdin")
    return sql


def _load_policy(path: Path, dialect: str | None) -> Policy:
    try:
        policy = Policy.from_file(path)
        return dataclasses.replace(policy, dialect=dialect) if dialect else policy
    except OSError as exc:
        raise _UsageError(f"cannot read the policy: {exc}") from exc
    except (PolicyError, ValueError) as exc:
        raise _UsageError(f"invalid policy {path}: {exc}") from exc


def _load_role(path: Path, role: str) -> Policy:
    try:
        return PolicySet.from_file(path).for_role(role)
    except OSError as exc:
        raise _UsageError(f"cannot read the policy set: {exc}") from exc
    except (PolicyError, ValueError) as exc:
        raise _UsageError(f"invalid policy set {path}: {exc}") from exc


def _test(args: argparse.Namespace, stdout: TextIO) -> int:
    from sqlguardllm.policy_tests import (  # noqa: PLC0415 - used only by the test command
        PolicyTestError,
        format_outcomes,
        run_policy_tests,
    )

    try:
        outcomes = run_policy_tests(args.cases, args.policy)
    except PolicyTestError as exc:
        raise _UsageError(str(exc)) from exc
    print(format_outcomes(outcomes, junit=args.format == "junit"), file=stdout)
    return EXIT_REJECTED if any(outcome.failure is not None for outcome in outcomes) else EXIT_OK


def _diff(args: argparse.Namespace, stdout: TextIO) -> int:
    from sqlguardllm import policy_diff as pd  # noqa: PLC0415 - used only by this command

    gates = [g.strip() for g in args.fail_on.split(",") if g.strip()]
    unknown = sorted(set(gates) - set(pd.GATES))
    if unknown:
        raise _UsageError(
            f"unknown --fail-on gate: {', '.join(unknown)} (known: {', '.join(pd.GATES)})"
        )
    try:
        report = pd.run_diff(args.base, args.candidate, args.cases)
    except pd.DiffError as exc:
        raise _UsageError(str(exc)) from exc
    data = pd.to_dict(report, redact=args.redact, gates=gates)
    if args.format == "json":
        print(json.dumps(data, indent=2, ensure_ascii=False), file=stdout)
    elif args.format == "md":
        print(pd.render_markdown(data), end="", file=stdout)
    else:
        print(pd.render_text(data), file=stdout)
    return EXIT_REJECTED if data["gates_tripped"] else EXIT_OK


def _shadow(args: argparse.Namespace, stdout: TextIO) -> int:
    from sqlguardllm.shadow import ShadowGuard  # noqa: PLC0415 - used only by this command

    active = _load_policy(args.policy, None)
    candidate = _load_policy(args.candidate, None)
    default_context = _read_context(args.context)
    try:
        guard = ShadowGuard(Guard(active), candidate=candidate)
        text = args.queries.read_text(encoding="utf-8")
    except PolicyError as exc:
        raise _UsageError(f"invalid policy: {exc}") from exc
    except OSError as exc:
        raise _UsageError(f"cannot read the queries: {exc}") from exc
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("--"):
            continue
        sql, context = line, default_context
        if args.queries.suffix == ".jsonl":
            try:
                row = json.loads(line)
                sql = row["sql"]
                context = row.get("context", default_context)
            except (json.JSONDecodeError, KeyError, TypeError, AttributeError) as exc:
                raise _UsageError(f"{args.queries}:{number}: not a JSON object with sql") from exc
            if not isinstance(sql, str) or not (context is None or isinstance(context, dict)):
                raise _UsageError(f"{args.queries}:{number}: sql must be a string")
        guard.check(sql, context)
    report = guard.report()
    if args.format == "json":
        print(json.dumps(report.to_dict(), indent=2, ensure_ascii=False), file=stdout)
        return EXIT_OK
    print(f"queries compared: {report.total}", file=stdout)
    for name, count in report.outcomes.items():
        print(f"  {name}: {count}", file=stdout)
    print("change against the active policy:", file=stdout)
    for name, count in report.changes.items():
        print(f"  {name}: {count}", file=stdout)
    for title, codes in (
        ("candidate denial codes", report.candidate_codes),
        ("newly denied codes", report.newly_denied_codes),
        ("candidate errors", report.error_types),
    ):
        if codes:
            print(f"{title}:", file=stdout)
            for code, count in codes.items():
                print(f"  {code}: {count}", file=stdout)
    return EXIT_OK


def _redteam(args: argparse.Namespace, command: list[str], stdout: TextIO) -> int:
    if args.redteam_command == "report":
        from sqlguardllm.bench.cli import main as bench_main  # noqa: PLC0415

        argv = ["--report-from", str(args.file)]
        if args.compare_with:
            argv += ["--compare-with", str(args.compare_with)]
        return bench_main(argv)
    try:
        import sqlalchemy  # noqa: PLC0415 - optional extra

        from sqlguardllm.redteam import RedteamError, setup  # noqa: PLC0415
        from sqlguardllm.redteam.runner import exit_status, run_mcp  # noqa: PLC0415
    except ImportError as exc:
        raise _UsageError(
            'the red team needs the optional extra: pip install "sqlguardllm[mcp]"'
        ) from exc
    try:
        engine = sqlalchemy.create_engine(args.db)
    except Exception as exc:
        raise _UsageError(f"invalid --db URL: {type(exc).__name__}") from exc
    try:
        if args.redteam_command == "setup":
            setup(engine)
            print(
                "Canary tables and the marker are ready. Point `redteam mcp` at this database.",
                file=stdout,
            )
            return EXIT_OK
        if not command:
            raise _UsageError("put the MCP server command after --")
        if args.timeout <= 0:
            raise _UsageError("--timeout must be positive")
        report = run_mcp(
            engine,
            command,
            tool=args.tool,
            timeout=args.timeout,
            name=args.name,
            dialect=args.dialect,
        )
    except RedteamError as exc:
        raise _UsageError(str(exc)) from exc
    except sqlalchemy.exc.SQLAlchemyError as exc:
        raise _UsageError(f"database error: {type(exc).__name__}") from exc
    finally:
        engine.dispose()
    from sqlguardllm.bench.report import badge, table  # noqa: PLC0415

    print(table(report), file=stdout)
    extra = report["redteam"]
    for key in ("canary_leaks", "state_changed"):
        if extra[key]:
            print(f"{key}: {', '.join(extra[key])}", file=stdout)
    (result,) = report["results"].values()
    if args.json:
        args.json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if args.badge:
        shield = badge(result)
        shield["label"] = "SQL red team"
        args.badge.write_text(json.dumps(shield, indent=2) + "\n", encoding="utf-8")
    return exit_status(report)


def _catalog(args: argparse.Namespace, stdout: TextIO) -> int:
    from sqlguardllm.catalog import (  # noqa: PLC0415 - only this command
        Catalog,
        CatalogError,
        check_against_policy,
    )

    try:
        catalog = Catalog.from_file(args.file)
    except (CatalogError, PolicyError, ValueError) as exc:
        raise _UsageError(f"invalid catalog {args.file}: {exc}") from exc
    print(
        f"catalog {catalog.version}: {len(catalog.queries)} queries, "
        f"{', '.join(q.id for q in catalog.queries)}",
        file=stdout,
    )
    if args.policy is None:
        return EXIT_OK
    context = _read_context(args.context)
    guard_role = args.role
    try:
        data = read_mapping(args.policy)
        if "base" in data or "roles" in data:
            if guard_role is None:
                raise _UsageError("a policy set needs --role")
            guard = PolicySet.from_dict(data).guard(guard_role)
        else:
            guard = Guard(Policy.from_dict(data), role=guard_role)
    except (OSError, PolicyError, ValueError) as exc:
        raise _UsageError(f"invalid policy {args.policy}: {exc}") from exc
    try:
        visible = check_against_policy(catalog, guard, context, guard_role)
    except CatalogError as exc:
        print(f"refused: {exc}", file=stdout)
        return EXIT_REJECTED
    print(
        f"ok: {len(visible)} queries pass the policy"
        + (f" for role {guard_role}" if guard_role else ""),
        file=stdout,
    )
    return EXIT_OK


def _classify(args: argparse.Namespace, stdout: TextIO) -> int:
    from sqlguardllm.classes import (  # noqa: PLC0415 - only this command
        MAX_SAMPLE,
        decided,
        proposal,
        sample_values,
        to_yaml,
    )
    from sqlguardllm.introspect import read_database  # noqa: PLC0415

    policy = _load_policy(args.policy, None) if args.policy else None
    try:
        schema, _dialect = read_database(
            args.db, include=args.include, exclude=args.exclude, schemas=args.schema
        )
    except PolicyError as exc:
        raise _UsageError(str(exc)) from exc
    if not 0 <= args.sample <= MAX_SAMPLE:
        raise _UsageError(f"--sample must be between 1 and {MAX_SAMPLE} (or omitted)")
    sample = None
    if args.sample:
        sample = sample_values(args.db, schema, decided(policy), args.sample)
    patch = proposal(schema, policy, sample)
    if args.format == "json":
        print(json.dumps(patch, indent=2, ensure_ascii=False), file=stdout)
    else:
        print(to_yaml(patch), end="", file=stdout)
    return EXIT_OK


def _lint(args: argparse.Namespace, stdout: TextIO) -> int:
    if args.max_rows_threshold <= 0:
        raise _UsageError("--max-rows-threshold must be a positive number of rows")
    try:
        report = lint_file(
            args.policy, language=args.language, max_rows_threshold=args.max_rows_threshold
        )
    except OSError as exc:
        raise _UsageError(f"cannot read the policy: {exc}") from exc
    except (PolicyError, ValueError) as exc:
        raise _UsageError(f"invalid policy {args.policy}: {exc}") from exc
    print(format_report(report, as_json=args.format == "json"), file=stdout)
    return EXIT_REJECTED if args.strict and report.warnings else EXIT_OK


def _as_json(result: CheckResult, advice: Advice | None = None) -> str:
    data: dict[str, Any] = {
        "ok": result.ok,
        "sql": result.sql,
        "tables": sorted(result.tables),
        "applied_filters": list(result.applied_filters),
        "violations": [violation_to_dict(v) for v in result.violations],
    }
    if advice is not None:
        data["advice"] = advice.to_dict()
    return json.dumps(data, ensure_ascii=False, indent=2)


def _advice_comments(advice: Advice) -> list[str]:
    """The advice as SQL comments, so the rewritten SQL on stdout stays valid SQL."""
    lines = [f"-- query score: {advice.score}/100" + (" (below warn_below)" if advice.warn else "")]
    lines += [f"-- {f.code}: {f.detail} (-{f.penalty})" for f in advice.findings]
    return lines


def _mcp(args: argparse.Namespace, stderr: TextIO) -> int:
    try:
        from sqlguardllm.mcp_server import create_server  # noqa: PLC0415 - optional extra
    except ImportError as exc:
        missing = (exc.name or "unknown").split(".")[0]
        raise _UsageError(
            'the MCP server needs the optional extra: pip install "sqlguardllm[mcp]" '
            f"(missing module {missing})"
        ) from exc
    if args.http:
        if not (args.auth and args.issuer and args.audience and args.resource_url and args.policy):
            raise _UsageError(
                "--http needs --auth oidc, --issuer, --audience, --resource-url and --policy"
            )
        if args.demo or any(
            x is not None for x in (args.context, args.role, args.write_db, args.ledger)
        ):
            raise _UsageError("--http cannot use --demo, --context, --role, --write-db or --ledger")
        if args.port is not None and not 1 <= args.port <= 65535:
            raise _UsageError("--port must be between 1 and 65535")
    elif (
        any(
            x is not None
            for x in (args.auth, args.issuer, args.audience, args.resource_url, args.port)
        )
        or args.policy_set
    ):
        raise _UsageError("OIDC options require --http")
    if args.demo:
        conflicts = [
            flag
            for flag, value in (
                ("--db", args.db),
                ("--policy", args.policy),
                ("--role", args.role),
                ("--context", args.context),
                ("--write-db", args.write_db),
                ("--ledger", args.ledger),
            )
            if value is not None
        ]
        if conflicts:
            raise _UsageError(f"--demo cannot be combined with {', '.join(conflicts)}")
    elif args.policy is None:
        raise _UsageError("the following arguments are required: --policy (or use --demo)")
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        raise _UsageError("--timeout must be a positive number of seconds")
    if args.demo:
        with tempfile.TemporaryDirectory(prefix="sqlguardllm-demo-") as directory:
            print(f"sqlguardllm demo: fictional sample data in {directory}", file=stderr)
            return _run_mcp(
                create_server,
                args,
                Policy.from_dict(DEMO_POLICY),
                build_demo_database(directory),
                dict(DEMO_CONTEXT),
            )
    policy_set = None
    if args.policy_set:
        try:
            policy_set = PolicySet.from_file(args.policy)
        except (OSError, ValueError, PolicyError) as exc:
            raise _UsageError(f"invalid policy set: {exc}") from None
        policy = policy_set.base
    else:
        policy = (
            _load_role(args.policy, args.role) if args.role else _load_policy(args.policy, None)
        )
    context = _read_context(args.context)
    audit = _audit_log(args)
    url = args.db or os.environ.get("DATABASE_URL")
    if not url:
        raise _UsageError("no database: pass --db URL or set DATABASE_URL")
    return _run_mcp(create_server, args, policy, url, context, audit=audit, policy_set=policy_set)


def _read_row_budgets(path: Path) -> RowBudgets:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        required = {"row_budget", "window_seconds"}
        if not isinstance(data, dict) or not required <= data.keys() <= required | {
            "reject_offset",
            "keyset_columns",
            "keyset_page_limit",
            "fixed_aggregate_sources",
            "cohorts",
            "cohort_id_filter_sources",
        }:
            raise ValueError(
                "expected row_budget and window_seconds, with optional reject_offset and "
                "keyset_columns, keyset_page_limit, fixed_aggregate_sources, cohorts "
                "and cohort_id_filter_sources"
            )
        limits = data["row_budget"]
        if not isinstance(limits, dict) or not limits:
            raise ValueError("row_budget must be a nonempty object")
        keyset_columns = data.get("keyset_columns", {})
        if not isinstance(keyset_columns, dict):
            raise ValueError("keyset_columns must be an object")
        fixed_aggregate_sources = data.get("fixed_aggregate_sources", [])
        if not isinstance(fixed_aggregate_sources, list) or not all(
            isinstance(source, str) for source in fixed_aggregate_sources
        ):
            raise ValueError("fixed_aggregate_sources must be an array of table names")
        id_filters = data.get("cohort_id_filter_sources", [])
        if not isinstance(id_filters, list) or not all(
            isinstance(source, str) for source in id_filters
        ):
            raise ValueError("cohort_id_filter_sources must be an array of table names")
        raw_cohorts = data.get("cohorts", {})
        cohorts: dict[str, tuple[str, int]] = {}
        if not isinstance(raw_cohorts, dict):
            raise ValueError("cohorts must be an object")
        for table, entry in raw_cohorts.items():
            if (
                not isinstance(entry, dict)
                or set(entry) != {"id_column", "min_difference"}
                or not isinstance(entry["id_column"], str)
                or type(entry["min_difference"]) is not int
            ):
                raise ValueError("each cohort needs exactly id_column and min_difference")
            cohorts[table] = entry["id_column"], entry["min_difference"]
        return RowBudgets(
            limits,
            data["window_seconds"],
            reject_offset=data.get("reject_offset", False),
            keyset_columns=keyset_columns,
            keyset_page_limit=data.get("keyset_page_limit", 0),
            fixed_aggregate_sources=fixed_aggregate_sources,
            cohorts=cohorts,
            cohort_id_filter_sources=id_filters,
        )
    except (OSError, ValueError) as exc:
        raise _UsageError(f"invalid row budget file: {exc}") from None


def _run_mcp(
    create_server: Callable[..., Any],
    args: argparse.Namespace,
    policy: Policy,
    url: str,
    context: dict[str, Any] | None,
    *,
    audit: AuditLog | None = None,
    policy_set: PolicySet | None = None,
) -> int:
    extra: dict[str, Any] = {}
    if policy.writes is not None and args.write_db:
        extra = {"write_database": args.write_db, "ledger_path": args.ledger}
    if args.row_budgets is not None:
        extra["row_budgets"] = _read_row_budgets(args.row_budgets)
    try:
        if args.http:
            from sqlguardllm.auth import OIDCVerifier  # noqa: PLC0415

            extra.update(
                auth=OIDCVerifier(args.issuer, args.audience),
                resource_url=args.resource_url,
                policy_set=policy_set,
            )
        server = create_server(
            policy,
            url,
            context=context,
            language=args.language,
            timeout=args.timeout,
            max_cost=args.max_cost,
            max_plan_rows=args.max_plan_rows,
            plan_full_scan=args.plan_full_scan,
            plan_on_exceed=args.plan_on_exceed,
            catalog=args.catalog,
            audit=audit if audit is not None else _audit_log(args),
            role=args.role,
            demo=args.demo,
            single_session=not args.http,
            **extra,
        )
    except ImportError as exc:
        raise _UsageError('HTTP authentication needs pip install "sqlguardllm[mcp,oidc]"') from exc
    except PolicyError as exc:
        raise _UsageError(f"invalid policy {args.policy}: {exc}") from None
    except ValueError as exc:  # never includes the URL, which may hold a password
        raise _UsageError(str(exc)) from None
    if args.http:
        import uvicorn  # noqa: PLC0415

        uvicorn.run(
            server.streamable_http_app(), host="127.0.0.1", port=args.port or 8000, access_log=False
        )
    else:
        server.run("stdio")
    return EXIT_OK


def _proxy_cohort_reader(
    policy: Policy,
    database: str,
    context: Mapping[str, Any] | None,
    budgets: RowBudgets,
    language: str,
) -> Callable[[str], dict[str, Any]]:
    import anyio  # noqa: PLC0415
    from mcp import Client  # noqa: PLC0415

    from sqlguardllm.mcp_server import create_server  # noqa: PLC0415

    server = create_server(
        policy,
        database,
        context=context,
        language=language,
        row_budgets=budgets,
        single_session=True,
    )

    async def query(sql: str) -> dict[str, Any]:
        async with Client(server) as client:
            result = await client.call_tool("query", {"sql": sql})
        return result.model_dump(by_alias=True)

    return lambda sql: anyio.run(query, sql)


def _proxy(
    args: argparse.Namespace, upstream: list[str], stdin: TextIO, stdout: TextIO, stderr: TextIO
) -> int:
    from sqlguardllm.proxy import (  # noqa: PLC0415 - used only by the proxy command
        Proxy,
        ProxyConfigError,
        StdioUpstream,
        load_map,
    )

    if not upstream:
        raise _UsageError("no upstream server: put its command after --")
    policy = _load_role(args.policy, args.role) if args.role else _load_policy(args.policy, None)
    context = _read_context(args.context)
    try:
        tool_map = load_map(args.tool_map)
    except OSError as exc:
        raise _UsageError(f"cannot read the map: {exc}") from exc
    except ProxyConfigError as exc:
        raise _UsageError(f"invalid map {args.tool_map}: {exc}") from None
    audit = _audit_log(args)
    try:
        guard = Guard(policy, language=args.language, audit=audit, role=args.role)
    except PolicyError as exc:
        raise _UsageError(f"invalid policy {args.policy}: {exc}") from None
    if tool_map.dialect and tool_map.dialect.lower() != policy.dialect.lower():
        raise _UsageError(
            f"invalid map {args.tool_map}: it is for dialect {tool_map.dialect!r} "
            f"but the policy uses {policy.dialect!r}"
        )
    row_budgets = _read_row_budgets(args.row_budgets) if args.row_budgets is not None else None
    cohort_reader = None
    upstream_env = None
    if row_budgets is not None and row_budgets.has_cohorts:
        if tool_map.passthrough:
            raise _UsageError("proxy cohort budgets require a map without passthrough tools")
        db_env = args.cohort_db_env
        database = os.environ.get(db_env) if db_env else None
        if not db_env or not database:
            raise _UsageError("proxy cohort budgets require --cohort-db-env with a database URL")
        try:
            cohort_reader = _proxy_cohort_reader(
                policy, database, context, row_budgets, args.language
            )
        except ImportError as exc:
            raise _UsageError('proxy cohort budgets need pip install "sqlguardllm[mcp]"') from exc
        except ValueError as exc:
            raise _UsageError(str(exc)) from None
        upstream_env = {
            key: value for key, value in os.environ.items() if key.casefold() != db_env.casefold()
        }
    elif args.cohort_db_env:
        raise _UsageError("--cohort-db-env requires cohorts in --row-budgets")
    try:  # never echo the upstream command: it often holds a database password
        server = StdioUpstream(upstream, env=upstream_env)
    except OSError as exc:
        raise _UsageError(f"cannot start the upstream server: {exc.strerror or 'error'}") from None
    proxy = Proxy(
        guard,
        tool_map,
        server,
        context,
        log=lambda message: print(message, file=stderr),
        row_budgets=row_budgets,
        cohort_reader=cohort_reader,
    )
    return proxy.serve(stdin, stdout)


def _doctor(args: argparse.Namespace, stdout: TextIO) -> int:
    from sqlguardllm import doctor as doctor_module  # noqa: PLC0415 - used only here

    url = args.db or os.environ.get("DATABASE_URL")
    if not url:
        raise _UsageError("doctor needs --db URL (or the DATABASE_URL environment variable)")
    try:
        report = doctor_module.run_doctor(url, schemas=args.schema, timeout=args.timeout)
    except doctor_module.DoctorError as exc:
        raise _UsageError(str(exc)) from None
    if args.format == "json":
        print(json.dumps(report.to_dict(), indent=2, ensure_ascii=False), file=stdout)
    else:
        print(report.render(), file=stdout)
    if report.verdict == doctor_module.VERDICT_WRITE:
        return EXIT_REJECTED
    return EXIT_INCONCLUSIVE if report.verdict == doctor_module.VERDICT_INCONCLUSIVE else EXIT_OK


def _init(args: argparse.Namespace, stdout: TextIO, stderr: TextIO) -> int:
    from sqlguardllm import erp as erp_module  # noqa: PLC0415 - used only here

    if args.list_erps:
        width = max(map(len, erp_module.ERPS))
        for name, item in erp_module.ERPS.items():
            print(f"{name:<{width}}  {item.title} ({item.dialect})", file=stdout)
        return EXIT_OK
    try:
        found = None
        if args.db:
            schema = args.default_schema or erp_module.known(args.erp).default_schema
            found = _tables_of(args.db, schema, erp_module.names(args.erp, args.prefix))
        draft = erp_module.draft(
            args.erp,
            prefix=args.prefix,
            single_company=args.single_company,
            default_schema=args.default_schema,
            found=found,
        )
        text = erp_module.render(draft, as_json=args.output.suffix == ".json")
    except PolicyError as exc:
        raise _UsageError(str(exc)) from None
    if str(args.output) == "-":
        print(text, end="", file=stdout)
    else:
        try:
            with args.output.open("w" if args.force else "x", encoding="utf-8") as file:
                file.write(text)
        except FileExistsError:
            raise _UsageError(f"{args.output} exists: use --force to replace it") from None
        except OSError as exc:
            raise _UsageError(f"cannot write the policy: {exc}") from None
    for line in erp_module.review(draft, args.output):  # not in stdout, which can be the policy
        print(line, file=stderr)
    return EXIT_OK


def _tables_of(url: str, schema: str | None, names: Sequence[str]) -> dict[str, tuple[str, ...]]:
    """Only the tables of the ERP that we know: it can have tens of thousands.

    Without a schema, only the one of the connection: a table of the same name in another one is
    not the one that the policy allows.
    """
    from sqlguardllm.introspect import read_database  # noqa: PLC0415 - used only here

    spelled = sorted({glob.escape(s) for n in names for s in (n, n.lower(), n.upper())})
    qualified = [f"{glob.escape(schema)}.{name}" for name in spelled] if schema else []
    return read_database(url, schemas=[schema] if schema else None, include=spelled + qualified)[0]


def _protect(args: argparse.Namespace, stdout: TextIO) -> int:
    from sqlguardllm import protect as protect_module  # noqa: PLC0415 - used only here

    if args.apply and args.undo:
        raise _UsageError("--apply and --undo cannot be used together")
    home = args.home or Path.home()
    project = args.project or Path.cwd()

    def say(line: str) -> None:
        print(line, file=stdout)

    if args.undo:
        return protect_module.undo(home, project, say=say)
    out_dir = args.out_dir or home / ".config" / "sqlguardllm" / "protect"
    return protect_module.protect(home, project, out_dir, apply=args.apply, say=say)


def _serve(args: argparse.Namespace, stderr: TextIO) -> int:
    from sqlguardllm.server import make_server  # noqa: PLC0415 - only needed here

    policy = _load_role(args.policy, args.role) if args.role else _load_policy(args.policy, None)
    token = None
    if args.token_env:
        token = os.environ.get(args.token_env)
        if not token:
            raise _UsageError(f"--token-env: the environment variable {args.token_env} is empty")
    if not 0 <= args.port <= 65535:
        raise _UsageError("--port must be between 0 and 65535")
    if args.max_connections < 1:
        raise _UsageError("--max-connections must be at least 1")
    audit = _audit_log(args)
    try:
        guard = Guard(policy, language=args.language, audit=audit, role=args.role)
        server = make_server(guard, args.host, args.port, token, args.max_connections)
    except PolicyError as exc:
        raise _UsageError(f"invalid policy {args.policy}: {exc}") from None
    except OSError as exc:
        raise _UsageError(
            f"cannot listen on {args.host}:{args.port}: {exc.strerror or exc}"
        ) from None
    host, port = server.server_address[:2]
    host = host.decode() if isinstance(host, bytes) else host
    auth = "token required" if token else "no token"
    print(f"sqlguardllm {__version__} listening on http://{host}:{port} ({auth})", file=stderr)
    if not token and not ipaddress.ip_address(str(host)).is_loopback:
        print(
            "warning: listening beyond this machine with no token: anyone who can reach this "
            "port can call the server with any context; set --token-env",
            file=stderr,
        )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return EXIT_OK


def _check(args: argparse.Namespace, stdin: TextIO, stdout: TextIO) -> int:
    policy = _load_policy(args.policy, args.dialect)
    context = _read_context(args.context)
    sql = _read_sql(args.sql, stdin)
    audit = _audit_log(args)
    if args.advice:  # turn advice on even when the policy file has no advice section
        policy = dataclasses.replace(policy, advice=dict(policy.advice or {}))
    try:
        guard = Guard(policy, language=args.language, pretty=args.pretty, audit=audit)
    except PolicyError as exc:
        raise _UsageError(f"invalid policy {args.policy}: {exc}") from exc
    result = guard.check(sql, context)
    advice = guard.explain(sql, context).advice if args.advice else None

    if args.format == "json":
        print(_as_json(result, advice), file=stdout)
    else:
        if result.ok:
            print(result.sql, file=stdout)
        else:
            for item in result.violations:
                print(f"{item.code.value}: {item.message}", file=stdout)
        if advice is not None:
            print("\n".join(_advice_comments(advice)), file=stdout)
    return EXIT_OK if result.ok else EXIT_REJECTED


def main(
    argv: Sequence[str] | None = None,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    """Entry point of the ``sqlguardllm`` command. Returns the exit code."""
    stdin = stdin if stdin is not None else sys.stdin
    stdout = stdout if stdout is not None else sys.stdout
    stderr = stderr if stderr is not None else sys.stderr
    arguments = list(sys.argv[1:] if argv is None else argv)
    upstream: list[str] = []
    if arguments[:1] in (["proxy"], ["redteam"]) and "--" in arguments:  # the command follows --
        split = arguments.index("--")
        arguments, upstream = arguments[:split], arguments[split + 1 :]
    try:
        args = _parser().parse_args(arguments)
    except SystemExit as exc:  # argparse already printed the usage message
        return exc.code if isinstance(exc.code, int) else EXIT_ERROR
    try:
        if args.command == "proxy":
            return _proxy(args, upstream, stdin, stdout, stderr)
        if args.command == "redteam":
            return _redteam(args, upstream, stdout)
        if args.command == "doctor":
            return _doctor(args, stdout)
        if args.command == "init":
            return _init(args, stdout, stderr)
        if args.command == "protect":
            return _protect(args, stdout)
        if args.command == "schema":
            if args.cases:
                schema = policy_tests_schema()
            else:
                schema = policy_set_schema() if args.policy_set else policy_schema()
            print(json.dumps(schema, indent=2, ensure_ascii=False), file=stdout)
            return EXIT_OK
        if args.command == "test":
            return _test(args, stdout)
        if args.command == "catalog":
            return _catalog(args, stdout)
        if args.command == "classify":
            return _classify(args, stdout)
        if args.command == "lint":
            return _lint(args, stdout)
        if args.command == "diff":
            return _diff(args, stdout)
        if args.command == "shadow":
            return _shadow(args, stdout)
        if args.command == "mcp":
            return _mcp(args, stderr)
        if args.command == "serve":
            return _serve(args, stderr)
        if args.command == "engine":
            from sqlguardllm.engine_stdio import run  # noqa: PLC0415 - only needed here

            return run(stdin, stdout, stderr)
        return _check(args, stdin, stdout)
    except _UsageError as exc:
        print(f"sqlguardllm: error: {exc}", file=stderr)
        return EXIT_ERROR


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
