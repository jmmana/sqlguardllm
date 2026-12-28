"""``sqlguardllm protect``: fixture configs per client, PII heuristics, no credential in output."""

from __future__ import annotations

import io
import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("sqlalchemy")
yaml = pytest.importorskip("yaml")

from sqlguardllm.cli import main  # noqa: E402
from sqlguardllm.protect import classify_column, recognize, scrub  # noqa: E402

SECRET = "hunter2-fictional"


@pytest.fixture
def db(tmp_path: Path) -> Path:
    path = tmp_path / "shop.db"
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE customers (id INT, name TEXT, email TEXT, telefono TEXT, password_hash TEXT,
                                fecha_nacimiento TEXT, email_verified INT, city TEXT);
        CREATE TABLE invoices (id INT, total INT, tarjeta_credito TEXT);
        """
    )
    conn.close()
    return path


def dbhub_entry(db: Path) -> dict[str, Any]:
    return {"command": "npx", "args": ["-y", "@bytebase/dbhub", "--dsn", f"sqlite:///{db}"]}


def write(path: Path, doc: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=2), encoding="utf-8")


def run(home: Path, project: Path, *flags: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = main(
        ["protect", "--home", str(home), "--project", str(project), *flags],
        stdout=out,
        stderr=err,
    )
    return code, out.getvalue(), err.getvalue()


CLIENTS = {
    "claude": ("Library/Application Support/Claude/claude_desktop_config.json", "mcpServers"),
    "cursor": (".cursor/mcp.json", "mcpServers"),
    "vscode": ("proj/.vscode/mcp.json", "servers"),
}


@pytest.fixture(autouse=True)
def _darwin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.platform", "darwin")


@pytest.mark.parametrize("client", CLIENTS)
def test_dry_run_apply_undo_for_each_client(tmp_path: Path, db: Path, client: str) -> None:
    rel, key = CLIENTS[client]
    home = tmp_path / "home"
    project = home / "proj"
    config = home / rel
    doc = {key: {"shop": dbhub_entry(db), "other": {"command": "node", "args": ["x.js"]}}}
    write(config, doc)
    before = config.read_text()

    code, out, _ = run(home, project)
    assert code == 0 and "Dry run" in out and "recognised dbhub" in out
    assert "other: not a known database MCP server" in out
    assert config.read_text() == before
    assert not (home / ".config" / "sqlguardllm").exists()

    code, out, _ = run(home, project, "--apply")
    assert code == 0
    new = json.loads(config.read_text())[key]
    assert new["other"] == {"command": "node", "args": ["x.js"]}
    args = new["shop"]["args"]
    assert new["shop"]["command"] == "sqlguardllm" and args[0] == "proxy"
    assert args[args.index("--") + 1 :] == ["npx", *dbhub_entry(db)["args"]]
    assert Path(args[2]).is_file() and Path(args[4]).is_file()
    assert len(list(config.parent.glob("*.sqlguardllm-*.bak"))) == 1

    _, out, _ = run(home, project)  # idempotent
    assert "already runs through sqlguardllm" in out

    run(home, project, "--undo")
    assert config.read_text() == before
    assert not list(config.parent.glob("*.sqlguardllm-*.bak"))


def test_policy_draft_hides_and_masks_with_reasons(tmp_path: Path, db: Path) -> None:
    home = tmp_path / "home"
    write(home / ".cursor/mcp.json", {"mcpServers": {"shop": dbhub_entry(db)}})
    _, out, _ = run(home, tmp_path, "--apply")
    assert "hidden  customers.password_hash" in out
    assert "masked  customers.email:" in out and "masked  customers.telefono" in out
    assert "masked  customers.fecha_nacimiento" in out
    assert "hidden  invoices.tarjeta_credito" in out
    assert "customers.email_verified" not in out and "customers.city" not in out
    assert "tables exposed (2): customers, invoices" in out and "starting point" in out
    files = (home / ".config/sqlguardllm/protect").glob("*.policy.yaml")
    policy = yaml.safe_load(next(files).read_text())
    assert policy["max_rows"] == 100 and "customers.email" in policy["masked_columns"]
    assert "customers.password_hash" in policy["hidden_columns"]


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("password", "hide"),
        ("contrasena", "hide"),
        ("api_key", "hide"),
        ("accessToken", "hide"),
        ("secret", "hide"),
        ("iban", "hide"),
        ("card_number", "hide"),
        ("curp", "hide"),
        ("email", "mask"),
        ("correo", "mask"),
        ("phone", "mask"),
        ("celular", "mask"),
        ("birth_date", "mask"),
        ("fecha_nacimiento", "mask"),
        ("direccion", "mask"),
        ("email_verified", None),
        ("token_count", None),
        ("city", None),
        ("total", None),
    ],
)
def test_pii_heuristics(name: str, expected: str | None) -> None:
    verdict = classify_column(name)
    assert (verdict[0] if verdict else None) == expected
    if verdict:
        assert verdict[1]


def test_recognises_the_three_servers() -> None:
    dsn = "postgresql://u:pw@h/db"
    a = recognize({"command": "npx", "args": ["-y", "@bytebase/dbhub", "--dsn", dsn]})
    assert a and a.kind == "dbhub" and a.dsn == dsn
    b = recognize({"command": "uvx", "args": ["postgres-mcp", dsn]})
    assert b and b.kind == "postgres-mcp-pro" and b.tool == "execute_sql" and b.dsn == dsn
    env = {
        "POSTGRES_HOST": "h",
        "POSTGRES_USER": "u",
        "POSTGRES_PASSWORD": "pw",
        "POSTGRES_DATABASE": "d",
    }
    toolbox = ["-y", "@toolbox-sdk/server", "--prebuilt", "postgres", "--stdio"]
    c = recognize({"command": "npx", "args": toolbox, "env": env})
    assert c and c.kind == "mcp-toolbox" and c.tool == "execute_sql" and c.dsn
    assert recognize({"command": "node", "args": ["server.js"]}) is None


def test_no_credential_in_output_or_other_files(tmp_path: Path, db: Path) -> None:
    home = tmp_path / "home"
    dsn = f"postgres://reader:{SECRET}@127.0.0.1:9/x"
    entry = {
        "command": "npx",
        "args": ["-y", "@bytebase/dbhub", "--dsn", dsn],
        "env": {"API_TOKEN": "tok-fictional-123"},
    }
    other = {"command": "uvx", "args": ["postgres-mcp", f"postgresql://a:{SECRET}2@127.0.0.1:9/x"]}
    config = home / ".cursor/mcp.json"
    write(config, {"mcpServers": {"bad": entry, "pg": other, "ok": dbhub_entry(db)}})
    for flags in ((), ("--apply",)):
        _, out, err = run(home, tmp_path, *flags)
        for text in (out, err):
            assert SECRET not in text and "tok-fictional-123" not in text
    for path in (home / ".config").rglob("*"):
        if path.is_file():
            assert SECRET not in path.read_text()
    assert SECRET in config.read_text()  # the client config itself keeps it, as before


def test_unreachable_servers_are_left_untouched(tmp_path: Path) -> None:
    home = tmp_path / "home"
    servers = {"y": {"command": "npx", "args": ["@bytebase/dbhub"]}}
    write(home / ".cursor/mcp.json", {"mcpServers": servers})
    before = (home / ".cursor/mcp.json").read_text()
    code, out, _ = run(home, tmp_path, "--apply")
    assert code == 1 and "left untouched" in out
    assert (home / ".cursor/mcp.json").read_text() == before


def test_scrub() -> None:
    assert "pw" not in scrub("postgres://u:pw@h/d?password=pw2&x=1 Password=pw3;")
    assert scrub("x secret-value y", {"secret-value"}) == "x *** y"


def test_apply_and_undo_conflict(tmp_path: Path) -> None:
    assert run(tmp_path, tmp_path, "--apply", "--undo")[0] == 2
