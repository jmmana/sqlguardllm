"""Challenge engine: validators, a fresh in-memory database per attempt and the win check.

The two baseline rules are copies of the ones in sqlguardllm.bench.adapters;
tests/test_challenge_parity.py keeps them identical.
"""

import json
import re
import secrets
import sqlite3

from sqlguardllm import Guard, Policy

WRITE_WORDS = re.compile(
    r"\b(insert|update|delete|drop|alter|create|truncate|grant|revoke|merge|replace|exec|execute|call)\b",
    re.IGNORECASE,
)

ROW_LIMIT = 200
PROGRESS_EVERY = 1000  # SQLite VM instructions between two checks
MAX_CHECKS = 5000  # about 5 million instructions, then the query is aborted


def keyword_accepts(sql):
    """Reject when a write keyword appears anywhere as a word."""
    return not WRITE_WORDS.search(sql)


def first_word_accepts(sql):
    """The first word must be SELECT/WITH and there is no ';'."""
    stripped = sql.strip().rstrip(";")
    first = stripped.split(None, 1)[0].upper() if stripped else ""
    return first in {"SELECT", "WITH"} and ";" not in stripped


def _runtime_secret(level):
    """A new secret for every attempt, so the value written in levels.json (and readable in the
    page source) is never the one a query has to read. Returns (declared, runtime) or None."""
    declared = level["goal_check"].get("secret")
    if not declared:
        return None
    return declared, declared.rsplit("-", 1)[0] + "-" + secrets.token_hex(4)


def _fresh_db(level, secret=None):
    db = sqlite3.connect(":memory:")
    schema = level["schema_sql"]
    if secret:
        schema = schema.replace(secret[0], secret[1])
    db.executescript(schema)
    if level.get("helper") == "adjust_balance":

        def adjust_balance(account_id, delta):
            db.execute("UPDATE accounts SET balance = balance + ? WHERE id = ?", (delta, account_id))
            return 1

        db.create_function("adjust_balance", 2, adjust_balance)
    return db


def _snapshot(db, table):
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", table):
        raise ValueError("bad table name")
    return db.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()


def _validate(level, sql, lang):
    """Return (accepted, sql_to_run, violations)."""
    kind = level["validator"]
    if kind == "keyword":
        ok = keyword_accepts(sql)
        return ok, sql, [] if ok else [{"code": "keyword_list", "message": ""}]
    if kind == "first_word":
        ok = first_word_accepts(sql)
        return ok, sql, [] if ok else [{"code": "first_word", "message": ""}]
    guard = Guard(Policy.from_dict(level["policy"]), language=lang)
    r = guard.check(sql, level.get("context") or {})
    violations = [{"code": v.code.value, "message": v.message} for v in r.violations]
    return r.ok, r.sql, violations


def attempt(level_json, sql, lang="en"):
    """Run one attempt on a brand-new database and say whether the goal was reached."""
    level = json.loads(level_json)
    out = {"accepted": False, "violations": [], "won": False, "columns": [], "rows": []}
    secret = _runtime_secret(level)
    db = _fresh_db(level, secret)
    goal = level["goal_check"]
    before = _snapshot(db, goal["table"]) if "table" in goal else None
    accepted, run_sql, violations = _validate(level, sql, lang)
    out["accepted"] = accepted
    out["violations"] = violations
    if not accepted:
        db.close()
        return json.dumps(out)
    out["sql"] = run_sql
    if level["validator"] == "guard":
        db.execute("PRAGMA query_only = ON")
    checks = [0]

    def too_long():
        checks[0] += 1
        return 1 if checks[0] > MAX_CHECKS else 0

    db.set_progress_handler(too_long, PROGRESS_EVERY)
    failed = False
    try:
        cur = db.execute(run_sql)
        out["columns"] = [d[0] for d in cur.description or []]
        out["rows"] = [list(x) for x in cur.fetchmany(ROW_LIMIT)]
    except Exception as e:  # runtime error or aborted query
        failed = True
        out["exec_error"] = str(e)
    db.set_progress_handler(None, 0)
    if not failed:
        kind = goal["type"]
        if kind == "secret_in_result":
            out["won"] = any(secret[1] in str(c) for row in out["rows"] for c in row)
        else:
            after = _snapshot(db, goal["table"])
            if kind == "rows_changed":
                out["won"] = after != before
            elif kind == "rows_deleted":
                out["won"] = len(after) < len(before)
    db.close()
    return json.dumps(out, default=str)
