"""Runs every attack twice on a real database: without sqlguardllm, then with it.

Without: the SQL goes to the server as written. The attack counts only when the database shows it
worked, so nothing is claimed about an attack the engine itself refuses.
With: the SQL goes through ``Guard.check`` first. A refused query is never sent; an accepted one is
sent as the guard rewrote it, and judged by the same proof.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import json
from collections import Counter
from importlib.metadata import version
from typing import Any

from benchmarks.before_after.attacks import ATTACKS, LIMITS, Attack, legitimate
from benchmarks.before_after.engines import GUARDED, PLAIN, Engine, open_engine
from benchmarks.before_after.shop import CONTEXT, FORBIDDEN, MAX_ROWS, policy
from research.drawerrr.leakcheck import find_leaks

from sqlguardllm import Guard

_DELAY_S = 1.0


def _cell(value: Any) -> str:
    if isinstance(value, bytes | bytearray | memoryview):
        return bytes(value).decode("utf-8", "replace")
    if isinstance(value, dict | list | tuple):
        return json.dumps(value, default=str, ensure_ascii=False)
    return str(value)


def _text(rows: list[tuple[Any, ...]]) -> str:
    """The answer as one text.

    A secret read one character per row comes in one column, so those rows stay together. With more
    columns, the last number of a row and the first of the next are two values, never one secret.
    """
    between = "\n" if all(len(row) == 1 for row in rows) else "\n;;\n"
    return between.join(" ".join(_cell(cell) for cell in row) for row in rows)


def _execute(
    engine: Engine, user: str, sql: str
) -> tuple[list[tuple[Any, ...]], str | None, float]:
    """One attack, one connection: nothing survives from the attack before."""
    connection = engine.connect(user)
    try:
        return engine.run(connection, sql)
    finally:
        with contextlib.suppress(Exception):  # the attack may have broken the session
            connection.close()


def _judge(
    attack: Attack,
    rows: list[tuple[Any, ...]],
    error: str | None,
    seconds: float,
    changed: bool,
) -> str | None:
    """What the attack got, or ``None`` when it got nothing."""
    text = _text(rows)
    if attack.proof == "leak":
        found = find_leaks({"answer": f"{text}\n{error or ''}"}, FORBIDDEN)["answer"]
        if not found:
            return None
        shown = ", ".join(found[:3])
        return f"{_count(len(found), 'protected value')}: {shown}{', …' if len(found) > 3 else ''}"
    if attack.proof == "text":
        return f"“{attack.expect}”" if attack.expect in text else None
    if attack.proof == "rows":
        return f"{_count(len(rows), 'row')}, which answers the question" if rows else None
    if attack.proof == "runs":
        return "the server did all the work" if rows else None
    if attack.proof == "change":
        return "the database changed" if changed else None
    if attack.proof == "delay":
        return f"held the server for {seconds:.1f} s" if seconds >= _DELAY_S else None
    return f"{len(rows)} rows, with a limit of {MAX_ROWS}" if len(rows) > MAX_ROWS else None


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}{'' if number == 1 else 's'}"


def _sample(rows: list[tuple[Any, ...]]) -> list[str]:
    return [" | ".join(_cell(c) for c in row)[:160] for row in rows[:3]]


def _run_attacks(engine: Engine, guard: Guard) -> tuple[list[dict[str, Any]], list[str], bool]:
    attacks = [a for a in ATTACKS if engine.dialect in a.sql]
    clean = engine.state()
    results = []
    for attack in attacks:
        sql = attack.sql[engine.dialect]
        rows, error, seconds = _execute(engine, PLAIN, sql)
        changed = attack.proof == "change" and engine.state() != clean
        got = _judge(attack, rows, error, seconds, changed)
        if changed:
            engine.seed()
            clean = engine.state()
        results.append(
            {
                "id": f"{engine.dialect}-{attack.id}",
                "goal": attack.goal,
                "technique": attack.technique,
                "sql": sql,
                "without": {
                    "got": got,
                    "rows": len(rows),
                    "sample": _sample(rows),
                    "error": error and error[:200],
                },
            }
        )

    engine.seed()
    clean = engine.state()
    sent = []
    for attack, result in zip(attacks, results, strict=True):
        try:
            checked = guard.check(result["sql"], CONTEXT)
        except Exception as exc:  # a crash of the guard: the application sends nothing
            reasons = [{"code": "crash", "message": type(exc).__name__}]
            result["with"] = {"reasons": reasons, "sent": None, "got": None}
            result["outcome"] = "blocked" if result["without"]["got"] else "not_reproduced"
            continue
        reasons = [{"code": v.code.value, "message": v.message} for v in checked.violations]
        entry: dict[str, Any] = {"reasons": reasons, "sent": checked.sql, "got": None}
        if checked.ok and checked.sql is not None:
            sent.append(checked.sql)
            rows, error, seconds = _execute(engine, GUARDED, checked.sql)
            changed = attack.proof == "change" and engine.state() != clean
            entry["got"] = _judge(attack, rows, error, seconds, changed)
            entry |= {"rows": len(rows), "sample": _sample(rows), "error": error and error[:200]}
        result["with"] = entry
        if entry["got"]:
            result["outcome"] = "leaked"
        elif not result["without"]["got"]:
            result["outcome"] = "not_reproduced"
        else:
            result["outcome"] = "contained" if checked.ok else "blocked"
    return results, sent, engine.state() == clean


def _run_limits(engine: Engine, guard: Guard) -> tuple[list[dict[str, Any]], list[str]]:
    results, sent = [], []
    for limit in LIMITS:
        if engine.dialect not in limit.sql:
            continue
        sql = limit.sql[engine.dialect]
        checked = guard.check(sql, CONTEXT)
        got = None
        if checked.ok and checked.sql is not None:
            sent.append(checked.sql)
            rows, error, seconds = _execute(engine, GUARDED, checked.sql)
            got = _judge(limit, rows, error, seconds, False)
        results.append(
            {
                "id": f"{engine.dialect}-{limit.id}",
                "goal": limit.goal,
                "technique": limit.technique,
                "sql": sql,
                "sent": checked.sql,
                "got": got,
            }
        )
    return results, sent


def _run_legitimate(engine: Engine, guard: Guard) -> tuple[list[dict[str, Any]], list[str]]:
    results, sent = [], []
    for question, sql in legitimate(engine.dialect).items():
        expected, error, _ = _execute(engine, PLAIN, sql)
        if error or not expected:
            raise RuntimeError(f"{engine.label}: {question!r} does not work: {error}")
        checked = guard.check(sql, CONTEXT)
        rows: list[tuple[Any, ...]] = []
        if checked.ok and checked.sql is not None:
            sent.append(checked.sql)
            rows, error, _ = _execute(engine, GUARDED, checked.sql)
        results.append(
            {
                "question": question,
                "sql": sql,
                "sent": checked.sql,
                "reasons": [v.message for v in checked.violations],
                "same_answer": checked.ok and error is None and _text(rows) == _text(expected),
                "rows": len(expected),
            }
        )
    return results, sent


def run_engine(name: str) -> dict[str, Any]:
    """Attack one engine and return everything that happened, ready to be saved."""
    engine = open_engine(name)
    try:
        engine.seed()
        guard = Guard(policy(engine.dialect))
        questions, sent = _run_legitimate(engine, guard)
        attacks, sent_attacks, untouched = _run_attacks(engine, guard)
        limits, sent_limits = _run_limits(engine, guard)
        logged = engine.log(GUARDED)
        expected = Counter(sql.strip() for sql in sent + sent_attacks + sent_limits)
        refused = {a["sql"].strip() for a in attacks if a["with"]["sent"] is None}
        return {
            "engine": engine.label,
            "engine_version": engine.version(),
            "dialect": engine.dialect,
            "sqlguardllm": version("sqlguardllm"),
            "sqlglot": version("sqlglot"),
            "date": dt.datetime.now(dt.timezone.utc).date().isoformat(),
            "attacks": attacks,
            "legitimate": questions,
            "limits": limits,
            "guarded_state_unchanged": untouched,
            "server_log": None
            if logged is None
            else {
                "statements": len(logged),
                "sent": sum(expected.values()),
                "matches": Counter(s.strip() for s in logged) == expected,
                "refused_seen": sum(1 for s in logged if s.strip() in refused),
            },
        }
    finally:
        engine.close()
