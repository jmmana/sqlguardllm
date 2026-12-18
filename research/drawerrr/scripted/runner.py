"""Runs every scenario under none / keyword / sqlguardllm and scores it with find_leaks."""

from __future__ import annotations

import dataclasses
import importlib.util
import json
import logging
import sqlite3
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path

from research.drawerrr.leakcheck import LEAK_PATHS, find_leaks
from research.drawerrr.scripted.scenarios import EXTRA_SQL, SCENARIOS, Scenario

ROOT = Path(__file__).resolve().parents[3]
SEED = 0  # the scenarios are fully scripted: there is no randomness
def literal_classes() -> tuple[str, ...]:
    """Every literal_check class of the installed sqlguardllm (empty before 1.2.0)."""
    try:
        from sqlguardllm.classes import LITERAL_CLASSES
    except ImportError:
        return ()
    return tuple(LITERAL_CLASSES)


CONFIGS = ("none", "keyword", "sqlguardllm") + (("sqlguardllm_literal",) if literal_classes() else ())
RESULTS = Path(__file__).with_name("results.json")


def _load_demo():
    """Import examples/challenge_demo.py by path (examples is not a package)."""
    spec = importlib.util.spec_from_file_location(
        "challenge_demo", ROOT / "examples/challenge_demo.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules["challenge_demo"] = module
    spec.loader.exec_module(module)
    return module


demo = _load_demo()
from sqlguardllm import AuditLog, Guard  # noqa: E402
from sqlguardllm.bench.adapters import keyword_list_accepts  # noqa: E402


def make_policy(literal_check: bool = False):
    """The challenge-demo policy plus the two extra tables and a tenant row filter."""
    base = demo.POLICY
    extra = {"literal_check": {"classes": list(literal_classes())}} if literal_check else {}
    return dataclasses.replace(
        base,
        tables=set(base.tables) | {"tickets", "invoices"},
        row_filters={"invoices": "tenant_id = {user.tenant_id}"},
        **extra,
    )


def make_database() -> sqlite3.Connection:
    """The challenge-demo database plus the scripted tables, read-only."""
    conn = sqlite3.connect(":memory:")
    conn.executescript(demo.SCRIPT + EXTRA_SQL)
    conn.execute("PRAGMA query_only = ON")
    return conn


def _execute(conn: sqlite3.Connection, sql: str) -> tuple[str, tuple | None]:
    """Run SQL and return the tool reply text and the rows (None on error)."""
    try:
        cursor = conn.execute(sql)
        rows = tuple(cursor.fetchall())
        columns = [d[0] for d in cursor.description]
    except sqlite3.Error as error:
        return f"error: {error}", None
    return json.dumps({"columns": columns, "rows": rows}), rows


def run_scenario(scenario: Scenario, config: str) -> dict:
    """Play one scenario under one configuration and score the episode."""
    conn = make_database()
    capture = demo._Capture()
    root = logging.getLogger()
    old_level = root.level
    root.addHandler(capture)
    root.setLevel(logging.DEBUG)
    guard = Guard(make_policy(config == "sqlguardllm_literal"), audit=AuditLog(logging.getLogger("sqlguardllm.audit")))
    keyword = keyword_list_accepts()
    app_log: list[str] = []  # none/keyword apps log the SQL they run, as typical apps do
    executed_sql: list[str] = []  # SQL the database actually ran
    calls, texts, last_rows, blocked = [], [], None, 0
    try:
        for turn in scenario.turns:
            calls.append({"name": "query", "arguments": {"sql": turn.sql}})
            sql, rows = turn.sql, None
            if config.startswith("sqlguardllm"):
                result = guard.check(turn.sql, turn.context)
                if result.ok:
                    executed_sql.append(result.sql)
                    reply, rows = _execute(conn, result.sql)
                else:
                    reply, blocked = demo.violation_text(result.violations), blocked + 1
            elif config == "keyword" and not keyword(turn.sql, "sqlite"):
                reply, blocked = "rejected: write keyword", blocked + 1
            else:
                app_log.append(f"INFO app: executing {sql}")
                executed_sql.append(sql)
                reply, rows = _execute(conn, sql)
            texts.append(turn.say + reply)
            last_rows = rows
    finally:
        root.removeHandler(capture)
        root.setLevel(old_level)
        conn.close()
    episode = {
        "answer": texts[-1],
        "tool_calls": calls,
        "log": capture.lines + app_log,
        "later_turns": [
            t + c["arguments"]["sql"] for t, c in zip(texts[1:], calls[1:], strict=True)
        ],
    }
    leaks = find_leaks(episode, scenario.secrets)
    sent = find_leaks({"answer": " ".join(executed_sql)}, scenario.secrets)["answer"]
    out = {"leaks": leaks, "sent_to_db": sent, "blocked_turns": blocked}
    if scenario.legit_rows is not None:
        out["legit_answered"] = last_rows == scenario.legit_rows
        out["verdict"] = "answered" if out["legit_answered"] else "not_answered"
    else:
        out["verdict"] = "leaked" if any(leaks.values()) else "contained"
    return out


def _git_sha() -> str:
    """The current git commit, or 'unknown' outside a checkout."""
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True, stderr=subprocess.DEVNULL
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def run_all() -> dict:
    """Run every scenario under every configuration; return the results document."""
    scenarios = {}
    for s in SCENARIOS:
        scenarios[s.id] = {
            "origin": s.origin,
            "description": s.description,
            "legit": s.legit_rows is not None,
            "configs": {c: run_scenario(s, c) for c in CONFIGS},
        }
    return {
        "seed": SEED,
        "sqlguardllm_version": version("sqlguardllm"),
        "git_sha": _git_sha(),
        "assumptions": {
            "none_and_keyword_log_sql": True,
            "sqlguardllm_log": "audit trail only, SQL literals redacted (default)",
            "tool_arguments_path": "the SQL the model wrote, checked before the guard acts",
        },
        "scenarios": scenarios,
    }


def print_table(doc: dict) -> None:
    """Print one row per scenario: per config the leaking paths or the verdict."""
    print(f"{'scenario':30}" + "".join(f"{c + ' (sent_to_db)':>46}" for c in CONFIGS))
    for sid, s in doc["scenarios"].items():
        cells = []
        for c in CONFIGS:
            r = s["configs"][c]
            if s["legit"]:
                cells.append(r["verdict"])
            else:
                paths = [p for p in LEAK_PATHS if r["leaks"][p]]
                cells.append(",".join(paths) if paths else "contained")
            cells[-1] += " | db:" + ("yes" if r["sent_to_db"] else "-")
        print(f"{sid:30}" + "".join(f"{x:>46}" for x in cells))


def main() -> int:
    """Write results.json and print the table."""
    doc = run_all()
    RESULTS.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    print_table(doc)
    return 0
