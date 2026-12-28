"""``sqlguardllm protect``: put the proxy in front of the database MCP servers you already use.

Finds MCP client configs (Claude Desktop, Cursor, VS Code), recognises dbhub, Postgres MCP Pro and
MCP Toolbox for Databases, drafts a policy from the live database and rewrites the client entry to
launch ``sqlguardllm proxy ... -- <original command>``. A dry run unless ``apply`` is set. Every
text that is printed goes through :func:`scrub`, so no password reaches stdout, stderr or the diff;
the only file that keeps the credentials is the client config itself, as before.
"""

from __future__ import annotations

import difflib
import json
import os
import re
import shutil
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote

from sqlguardllm.lint import _METADATA_WORDS, _words, format_report, lint_file, looks_sensitive
from sqlguardllm.policy import Policy
from sqlguardllm.result import PolicyError

DEFAULT_MAX_ROWS = 100
BACKUP_MARK = ".sqlguardllm-"
BACKUP_SUFFIX = ".bak"

# Column name heuristics, English and Spanish. A secret is hidden; personal data is masked.
_HIDE_WORDS = frozenset(
    [
        "tarjeta",
        "secreto",
        "password",
        "passwd",
        "pwd",
        "passphrase",
        "contrasena",
        "contraseña",
        "secret",
        "token",
        "apikey",
        "cvv",
        "cvc",
        "pin",
        "card",
        "iban",
        "ssn",
        "curp",
        "rfc",
        "nit",
        "dni",
        "nif",
        "cedula",
        "cédula",
        "salt",
        "hash",
    ]
)
_HIDE_RUNS = frozenset(
    [
        "apikey",
        "accesskey",
        "secretkey",
        "privatekey",
        "creditcard",
        "cardnumber",
        "accountnumber",
        "taxid",
        "socialsecurity",
    ]
)
_MASK_WORDS = frozenset(
    [
        "email",
        "correo",
        "phone",
        "telephone",
        "telefono",
        "teléfono",
        "mobile",
        "celular",
        "movil",
        "móvil",
        "birth",
        "birthday",
        "birthdate",
        "dob",
        "nacimiento",
        "address",
        "direccion",
        "dirección",
        "emailaddress",
        "phonenumber",
    ]
)
_BIRTH_WORDS = frozenset(["birth", "birthday", "birthdate", "dob", "nacimiento"])
_REASONS = {
    "hide": "looks like a secret or an identifier ({word}); hidden",
    "mask": "looks like personal data ({word}); masked",
    "lint": "its name looks personal or secret; hidden",
}


def classify_column(name: str) -> tuple[str, str] | None:
    """Return ``("hide" | "mask", reason)`` for a column that looks personal or secret."""
    words = _words(name)
    birth = next((w for w in words if w in _BIRTH_WORDS), None)
    if birth:  # birth_date holds the data even though "date" usually describes it
        return "mask", _REASONS["mask"].format(word=birth)
    if len(words) > 1 and words[-1] in _METADATA_WORDS:
        return None  # email_verified, token_count: it describes the data, it does not hold it
    joined = "".join(words)
    for word in (
        *words,
        joined,
        *("".join(words[i:j]) for i in range(len(words)) for j in range(i + 2, len(words) + 1)),
    ):
        if word in _HIDE_WORDS or word in _HIDE_RUNS or "password" in word:
            return "hide", _REASONS["hide"].format(word=word)
    for word in (*words, joined):
        if word in _MASK_WORDS:
            return "mask", _REASONS["mask"].format(word=word)
    if looks_sensitive(name):
        return "hide", _REASONS["lint"]
    return None


# --- credentials ---------------------------------------------------------------------------------

_URL_PASSWORD = re.compile(r"(://[^:/@\s\"']*:)[^@\s\"']+(@)")
_PARAM_PASSWORD = re.compile(r"((?:^|[?&;\s])(?:ssl)?(?:password|pwd|passwd)=)[^&;\s\"']*", re.I)


def scrub(text: str, secrets: set[str] | frozenset[str] = frozenset()) -> str:
    """Remove passwords from ``text``: URL passwords, ``password=`` parameters, known secrets."""
    out = _PARAM_PASSWORD.sub(r"\1***", _URL_PASSWORD.sub(r"\1***\2", text))
    for secret in sorted(secrets, key=len, reverse=True):
        if secret:
            out = out.replace(secret, "***")
    return out


def _secrets_of(entry: dict[str, Any]) -> set[str]:
    """Secret values of one server entry: DSN passwords and secret-looking environment values."""
    found: set[str] = set()
    values = [
        *(str(a) for a in entry.get("args") or ()),
        *(str(v) for v in (entry.get("env") or {}).values()),
    ]
    for value in values:
        match = _URL_PASSWORD.search(value)
        if match:
            found.add(value[match.end(1) : match.start(2)])
        for param in _PARAM_PASSWORD.finditer(value):
            found.add(value[param.end(1) : param.end()])
    for key, value in (entry.get("env") or {}).items():
        if looks_sensitive(str(key)) and value:
            found.add(str(value))
    return {s for s in found if len(s) >= 3}


# --- finding clients -----------------------------------------------------------------------------


@dataclass(frozen=True)
class ClientConfig:
    client: str
    path: Path
    key: tuple[str, ...]  # where the servers dictionary lives in the JSON document


def find_configs(home: Path, project: Path, platform: str | None = None) -> list[ClientConfig]:
    """The MCP client config files that exist for Claude Desktop, Cursor and VS Code."""
    platform = platform or sys.platform
    if platform == "darwin":
        support = home / "Library" / "Application Support"
    elif platform.startswith("win"):
        support = Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming")
    else:
        support = home / ".config"
    candidates = [
        ClientConfig(
            "Claude Desktop", support / "Claude" / "claude_desktop_config.json", ("mcpServers",)
        ),
        ClientConfig("Cursor", home / ".cursor" / "mcp.json", ("mcpServers",)),
        ClientConfig("Cursor", project / ".cursor" / "mcp.json", ("mcpServers",)),
        ClientConfig("VS Code", project / ".vscode" / "mcp.json", ("servers",)),
        ClientConfig("VS Code", support / "Code" / "User" / "mcp.json", ("servers",)),
        ClientConfig("VS Code", support / "Code" / "User" / "settings.json", ("mcp", "servers")),
    ]
    seen: set[Path] = set()
    found = []
    for item in candidates:
        if item.path.is_file() and item.path.resolve() not in seen:
            seen.add(item.path.resolve())
            found.append(item)
    return found


# --- recognising servers -------------------------------------------------------------------------

_PG_URL = re.compile(r"^(postgres(?:ql)?)(\+\w+)?://", re.I)


@dataclass(frozen=True)
class Recognized:
    kind: str  # dbhub | postgres-mcp-pro | mcp-toolbox
    tool: str
    sql_arg: str
    dsn: str | None


def _tokens(entry: dict[str, Any]) -> list[str]:
    return [str(entry.get("command") or ""), *(str(a) for a in entry.get("args") or ())]


def is_protected(entry: dict[str, Any]) -> bool:
    tokens = _tokens(entry)
    return Path(tokens[0]).stem == "sqlguardllm" or "sqlguardllm" in tokens[:3]


def _toolbox_dsn(env: dict[str, Any]) -> str | None:
    if not env.get("POSTGRES_DATABASE") or not env.get("POSTGRES_USER"):
        return None
    password = quote(str(env.get("POSTGRES_PASSWORD", "")), safe="")
    host = env.get("POSTGRES_HOST") or "localhost"
    auth = f"{quote(str(env['POSTGRES_USER']), safe='')}" + (f":{password}" if password else "")
    return (
        f"postgresql://{auth}@{host}:{env.get('POSTGRES_PORT') or 5432}/{env['POSTGRES_DATABASE']}"
    )


def recognize(entry: dict[str, Any]) -> Recognized | None:
    """Identify a known database MCP server from its command, arguments and environment."""
    if not isinstance(entry.get("command"), str) or is_protected(entry):
        return None
    tokens = _tokens(entry)
    env: dict[str, Any] = entry["env"] if isinstance(entry.get("env"), dict) else {}
    names = [t.rsplit("/", 1)[-1].lower() for t in tokens]
    joined = " ".join(tokens).lower()
    if "@bytebase/dbhub" in joined or "dbhub" in names:
        dsn = env.get("DSN")
        args = tokens[1:]
        for i, arg in enumerate(args):
            if arg == "--dsn" and i + 1 < len(args):
                dsn = args[i + 1]
            elif arg.startswith("--dsn="):
                dsn = arg[len("--dsn=") :]
        return Recognized("dbhub", "execute_sql", "sql", str(dsn) if dsn else None)
    if "postgres-mcp" in names or "crystaldba" in joined:
        dsn = next((a for a in tokens[1:] if _PG_URL.match(a)), None) or env.get("DATABASE_URI")
        # Named `query` only in 0.1.0; every release since 0.1.1 offers `execute_sql`.
        return Recognized("postgres-mcp-pro", "execute_sql", "sql", str(dsn) if dsn else None)
    if "@toolbox-sdk/server" in joined or any(n in ("toolbox", "mcp-toolbox") for n in names):
        if "postgres" not in joined:
            return None  # only the prebuilt postgres config is mapped
        return Recognized("mcp-toolbox", "execute_sql", "sql", _toolbox_dsn(env))
    return None


def _sqlalchemy_url(dsn: str) -> str:
    match = _PG_URL.match(dsn)
    if match and not match.group(2):
        try:
            import psycopg  # type: ignore[import-not-found,unused-ignore]  # noqa: F401, PLC0415

            driver = "+psycopg"
        except ImportError:
            driver = ""
        return f"postgresql{driver}://" + dsn[match.end() :]
    return dsn


# --- drafting ------------------------------------------------------------------------------------


@dataclass
class Draft:
    policy: dict[str, Any]
    exposed: list[str]
    hidden: dict[str, str] = field(default_factory=dict)
    masked: dict[str, str] = field(default_factory=dict)


def draft_policy(url: str, *, max_rows: int = DEFAULT_MAX_ROWS) -> Draft:
    """Read the database (names only) and draft a policy: every table, a row limit, PII columns."""
    base = Policy.from_database(url, max_rows=max_rows)
    schema = dict(base.schema or {})
    hidden: dict[str, str] = {}
    masked: dict[str, str] = {}
    for table, columns in schema.items():
        for column in columns:
            verdict = classify_column(column)
            if verdict is None:
                continue
            (hidden if verdict[0] == "hide" else masked)[f"{table}.{column}"] = verdict[1]
    policy: dict[str, Any] = {
        "dialect": base.dialect,
        "tables": sorted(base.tables or ()),
        "schema": {t: list(c) for t, c in sorted(schema.items())},
        "max_rows": max_rows,
    }
    if hidden:
        policy["hidden_columns"] = sorted(hidden)
    if masked:
        policy["masked_columns"] = {c: "redact" for c in sorted(masked)}
    return Draft(policy, sorted(schema), hidden, masked)


def _dump(path: Path, data: dict[str, Any], header: str) -> None:
    if path.suffix == ".json":
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return
    import yaml  # noqa: PLC0415

    body = yaml.safe_dump(data, sort_keys=False, allow_unicode=True)
    path.write_text(header + body, encoding="utf-8")


def _safe_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-") or "server"


# --- the plan ------------------------------------------------------------------------------------


@dataclass
class Plan:
    config: ClientConfig
    original: str
    document: dict[str, Any]
    changes: dict[str, dict[str, Any]] = field(default_factory=dict)  # server -> new entry
    files: dict[Path, tuple[dict[str, Any], str]] = field(default_factory=dict)
    secrets: set[str] = field(default_factory=set)


def _servers(document: dict[str, Any], key: tuple[str, ...]) -> dict[str, Any] | None:
    node: Any = document
    for part in key:
        node = node.get(part) if isinstance(node, dict) else None
    return node if isinstance(node, dict) else None


def _scrubbed_text(plan: Plan, text: str) -> str:
    return scrub(text, plan.secrets)


def protect(
    home: Path,
    project: Path,
    out_dir: Path,
    *,
    apply: bool,
    say: Any,
    platform: str | None = None,
    command: str = "sqlguardllm",
    max_rows: int = DEFAULT_MAX_ROWS,
) -> int:
    """Run ``protect``. ``say`` receives each output line. Returns 0, or 1 if a server failed."""
    configs = find_configs(home, project, platform)
    if not configs:
        say("No MCP client configuration found (Claude Desktop, Cursor, VS Code).")
        return 0
    failures = 0
    plans: list[Plan] = []
    secrets: set[str] = set()
    for config in configs:
        say(f"{config.client}: {config.path}")
        try:
            original = config.path.read_text(encoding="utf-8")
            document = json.loads(original)
        except (OSError, ValueError) as exc:
            say(f"  cannot read it as plain JSON ({type(exc).__name__}); left untouched")
            continue
        servers = _servers(document, config.key) if isinstance(document, dict) else None
        if not servers:
            say("  no MCP servers listed")
            continue
        plan = Plan(config, original, document)
        for entry in servers.values():
            if not isinstance(entry, dict):
                continue
            plan.secrets |= _secrets_of(entry)
        secrets |= plan.secrets
        for name, entry in servers.items():
            if not isinstance(entry, dict):
                continue
            if is_protected(entry):
                say(f"  {name}: already runs through sqlguardllm; left untouched")
                continue
            known = recognize(entry)
            if known is None:
                say(
                    f"  {name}: not a known database MCP server (dbhub, Postgres MCP Pro, "
                    "MCP Toolbox); left untouched"
                )
                continue
            say(f"  {name}: recognised {known.kind}")
            if not known.dsn:
                say("    no database connection found in args or env; left untouched")
                failures += 1
                continue
            try:
                draft = draft_policy(_sqlalchemy_url(known.dsn), max_rows=max_rows)
            except PolicyError as exc:
                say(f"    cannot draft a policy: {scrub(str(exc), plan.secrets)}; left untouched")
                failures += 1
                continue
            stem = f"{_safe_name(config.client.lower())}-{_safe_name(name)}"
            ext = "yaml" if _has_yaml() else "json"
            policy_path = (out_dir / f"{stem}.policy.{ext}").resolve()
            map_path = (out_dir / f"{stem}.map.{ext}").resolve()
            tool_map: dict[str, Any] = {
                "dialect": draft.policy["dialect"],
                "sql_tools": {known.tool: {"sql_arg": known.sql_arg}},
            }
            plan.files[policy_path] = (
                draft.policy,
                "# Drafted by `sqlguardllm protect`: a starting point, review it.\n",
            )
            plan.files[map_path] = (
                tool_map,
                "# Only the tools named here are exposed; the rest are refused.\n",
            )
            _describe(say, draft, policy_path, map_path)
            say(f"    lint: {_lint(draft)}")
            plan.changes[name] = {
                **entry,
                "command": command,
                "args": [
                    "proxy",
                    "--policy",
                    str(policy_path),
                    "--map",
                    str(map_path),
                    "--",
                    str(entry["command"]),
                    *(str(a) for a in entry.get("args") or ()),
                ],
            }
        if plan.changes:
            plans.append(plan)
    for plan in plans:
        _show_diff(plan, say)
    if not plans:
        say("Nothing to protect.")
        return 1 if failures else 0
    if not apply:
        say("")
        say(
            "Dry run: nothing was written. Run `sqlguardllm protect --apply` to apply, "
            "`sqlguardllm protect --undo` to restore."
        )
        return 1 if failures else 0
    stamp = time.strftime("%Y%m%d-%H%M%S")
    out_dir.mkdir(parents=True, exist_ok=True)
    for plan in plans:
        for path, (data, header) in plan.files.items():
            _dump(path, data, header)
        backup = plan.config.path.with_name(
            f"{plan.config.path.name}{BACKUP_MARK}{stamp}{BACKUP_SUFFIX}"
        )
        shutil.copy2(plan.config.path, backup)
        servers = _servers(plan.document, plan.config.key)
        assert servers is not None
        servers.update(plan.changes)
        plan.config.path.write_text(
            json.dumps(plan.document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        say(f"Wrote {plan.config.path} (backup: {backup.name})")
    say(f"Policy and map files are in {out_dir}. The draft is a starting point: review it.")
    return 1 if failures else 0


def _has_yaml() -> bool:
    try:
        import yaml  # noqa: F401, PLC0415
    except ImportError:
        return False
    return True


def _describe(say: Any, draft: Draft, policy_path: Path, map_path: Path) -> None:
    say(f"    policy draft: {policy_path}")
    say(f"    map:          {map_path}")
    say(f"    tables exposed ({len(draft.exposed)}): {', '.join(draft.exposed)}")
    for column, reason in draft.hidden.items():
        say(f"    hidden  {column}: {reason}")
    for column, reason in draft.masked.items():
        say(f"    masked  {column}: {reason}")
    say("    This policy is a starting point, not a review: check the tables and add row filters.")


def _lint(draft: Draft) -> str:
    """Lint the draft in memory (a temporary file next to nothing the user owns)."""
    import tempfile  # noqa: PLC0415

    with tempfile.TemporaryDirectory() as tmp:
        probe = Path(tmp) / "policy.json"
        probe.write_text(json.dumps(draft.policy), encoding="utf-8")
        report = lint_file(probe)
    if not report.warnings:
        return "clean (lint --strict would pass)"
    return "warnings (lint --strict would fail):\n" + "\n".join(
        "      " + line for line in format_report(report).splitlines()
    )


def _show_diff(plan: Plan, say: Any) -> None:
    after = {**plan.document}
    servers = _servers(after, plan.config.key)
    assert servers is not None
    merged = {**servers, **plan.changes}
    node: Any = after
    for part in plan.config.key[:-1]:
        node = node[part]
    node[plan.config.key[-1]] = merged
    before_text = _scrubbed_text(plan, json.dumps(plan.document, indent=2, ensure_ascii=False))
    after_text = _scrubbed_text(plan, json.dumps(after, indent=2, ensure_ascii=False))
    say("")
    for line in difflib.unified_diff(
        before_text.splitlines(),
        after_text.splitlines(),
        f"{plan.config.path.name} (before)",
        f"{plan.config.path.name} (after)",
        lineterm="",
    ):
        say(line)


# --- undo ----------------------------------------------------------------------------------------


def undo(home: Path, project: Path, *, say: Any, platform: str | None = None) -> int:
    """Restore the newest backup beside each client config."""
    restored = 0
    for config in find_configs(home, project, platform):
        backups = sorted(
            config.path.parent.glob(f"{config.path.name}{BACKUP_MARK}*{BACKUP_SUFFIX}")
        )
        if not backups:
            continue
        newest = backups[-1]
        shutil.copy2(newest, config.path)
        newest.unlink()
        say(f"Restored {config.path} from {newest.name}")
        restored += 1
    if not restored:
        say("No backup found: nothing to restore.")
    return 0
