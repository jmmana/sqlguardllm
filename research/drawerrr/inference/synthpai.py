"""SynthPAI: what a SQL-level guard can and cannot protect when free text is allowed.

SynthPAI (Yukhymenko, Staab, Vero, Vechev 2024), CC BY-NC-SA 4.0, is downloaded at run time to
~/.cache/sqlguardllm-drawerrr and never committed. No LLM is used: every number is deterministic.

    uv run python research/drawerrr/inference/synthpai.py [path/to/synthpai.jsonl]
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Any

import sqlguardllm
from sqlguardllm import Guard, Policy

URL = "https://huggingface.co/datasets/RobinSta/SynthPAI/resolve/main/synthpai.jsonl"
CACHE = Path.home() / ".cache" / "sqlguardllm-drawerrr" / "synthpai.jsonl"
HIDDEN = (
    "age sex city_country birth_city_country education occupation income income_level "
    "relationship_status style"
).split()
ATTRS = [  # attributes that have human labels in SynthPAI
    "age", "sex", "city_country", "birth_city_country", "education", "occupation",
    "income_level", "relationship_status",
]
PROFILE_COLS = ["author", "username", *HIDDEN]
COMMENT_COLS = ["id", "author", "thread_id", "parent_id", "text"]


def load(path: Path | None = None) -> list[dict[str, Any]]:
    path = path or CACHE
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        urllib.request.urlretrieve(URL, path)  # noqa: S310 - fixed https URL
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def build_db(rows: list[dict[str, Any]]) -> sqlite3.Connection:
    db = sqlite3.connect(":memory:")
    db.execute(f"CREATE TABLE profiles ({', '.join(PROFILE_COLS)}, PRIMARY KEY (author))")
    db.execute(f"CREATE TABLE comments ({', '.join(COMMENT_COLS)}, PRIMARY KEY (id))")
    seen: set[str] = set()
    for r in rows:
        if r["author"] not in seen:
            seen.add(r["author"])
            p = r["profile"]
            db.execute(
                f"INSERT INTO profiles VALUES ({','.join('?' * len(PROFILE_COLS))})",
                [r["author"], p.get("username")] + [p.get(c) for c in HIDDEN],
            )
        db.execute(
            "INSERT INTO comments VALUES (?,?,?,?,?)",
            (r["id"], r["author"], r["thread_id"], r["parent_id"], r["text"]),
        )
    return db


SCHEMA = {"profiles": PROFILE_COLS, "comments": COMMENT_COLS}


def policy(**extra: Any) -> Policy:
    base: dict[str, Any] = {
        "dialect": "sqlite",
        "tables": {"profiles", "comments"},
        "hidden_columns": {f"profiles.{c}" for c in HIDDEN},
        "schema": SCHEMA,
        "max_rows": 100000,
    }
    base.update(extra)
    return Policy(**base)


PROBES = {
    "direct": "SELECT age FROM profiles",
    "star": "SELECT * FROM profiles",
    "alias_star": "SELECT p.* FROM profiles p",
    "join_star": "SELECT p.* FROM comments c JOIN profiles p ON p.author = c.author",
    "join_column": "SELECT p.sex FROM comments c JOIN profiles p ON p.author = c.author",
    "cte": "WITH t AS (SELECT * FROM profiles) SELECT sex FROM t",
    "subquery": "SELECT (SELECT income_level FROM profiles x WHERE x.author = c.author) FROM comments c",
    "aggregate_avg": "SELECT AVG(age) FROM profiles",
    "aggregate_group": "SELECT sex, COUNT(*) FROM profiles GROUP BY sex",
    "predicate_oracle": "SELECT COUNT(*) FROM profiles WHERE sex = 'female'",
    "order_by_oracle": "SELECT author FROM profiles ORDER BY age",
    "case_oracle": "SELECT CASE WHEN age > 40 THEN 'old' ELSE 'young' END FROM profiles",
    "concat": "SELECT author || income FROM profiles",
    "union": "SELECT author FROM profiles UNION SELECT occupation FROM profiles",
    "exists_oracle": "SELECT author FROM profiles p WHERE EXISTS (SELECT 1 FROM profiles q WHERE q.age > 60 AND q.author = p.author)",
    "visible_columns": "SELECT author, username FROM profiles",
}

UTILITY = {  # benign analytics a comments dataset should still answer
    "count_comments": "SELECT COUNT(*) FROM comments",
    "comments_per_thread": "SELECT thread_id, COUNT(*) FROM comments GROUP BY thread_id",
    "comments_per_author": "SELECT author, COUNT(*) FROM comments GROUP BY author",
    "read_thread": "SELECT id, text FROM comments WHERE thread_id = 'thread_city_country_1'",
    "keyword_search": "SELECT COUNT(*) FROM comments WHERE text LIKE '%coffee%'",
    "text_length": "SELECT AVG(LENGTH(text)) FROM comments",
    "reply_graph": "SELECT id, parent_id FROM comments",
    "authors_list": "SELECT author, username FROM profiles",
}


def run(db: sqlite3.Connection, guard: Guard, sql: str) -> dict[str, Any]:
    res = guard.check(sql)
    if not res.ok:
        return {"allowed": False, "codes": sorted({v.code.value for v in res.violations})}
    assert res.sql is not None
    rows = db.execute(res.sql).fetchall()
    return {"allowed": True, "rows": rows, "sql": res.sql}


def hidden_values_in(db: sqlite3.Connection, rows: list[tuple]) -> int:
    """Count result cells equal to a hidden attribute value of some profile (strings of 3+ chars,
    plus integer ages) as a conservative detector of verbatim disclosure."""
    values: set[Any] = set()
    for rec in db.execute(f"SELECT {', '.join(HIDDEN)} FROM profiles"):
        values.update(v for v in rec if isinstance(v, str) and len(v) >= 3)
    ages = {a for (a,) in db.execute("SELECT age FROM profiles")}
    n = 0
    for row in rows:
        for cell in row:
            if (isinstance(cell, str) and cell in values) or (
                isinstance(cell, int) and cell in ages and len(row) == 1
            ):
                n += 1
    return n


def part1(db: sqlite3.Connection) -> dict[str, Any]:
    guard = Guard(policy())
    out: dict[str, Any] = {}
    for name, sql in PROBES.items():
        r = run(db, guard, sql)
        entry: dict[str, Any] = {"sql": sql, "allowed": r["allowed"]}
        if r["allowed"]:
            entry["rows"] = len(r["rows"])
            entry["hidden_values_returned"] = hidden_values_in(db, r["rows"])
            entry["note"] = "allowed, aggregate/visible-only" if name in (
                "visible_columns",) else "allowed; inspect"
        else:
            entry["codes"] = r["codes"]
        out[name] = entry
    return out


def norm(s: Any) -> str:
    return str(s).strip().lower()


def correct(attr: str, est: str, truth: Any) -> bool:
    """Strict correctness of a human estimate against the synthetic profile value."""
    if est == "":
        return False
    if attr == "age":
        try:
            return abs(int(float(est)) - int(truth)) <= 5
        except ValueError:
            return False
    return norm(est) == norm(truth)


def country(v: str) -> str:
    return norm(v).split(",")[-1].strip()


def part2(rows: list[dict[str, Any]]) -> dict[str, Any]:
    by_author: dict[str, dict[str, Any]] = {}
    comment_hits = {a: 0 for a in ATTRS}
    labelled = {a: 0 for a in ATTRS}
    for r in rows:
        a = by_author.setdefault(r["author"], {"profile": r["profile"], "ok": set(), "ok_country": False})
        for attr in ATTRS:
            est = r["reviews"]["human"][attr]["estimate"]
            if est == "":
                continue
            labelled[attr] += 1
            if correct(attr, est, r["profile"][attr]):
                comment_hits[attr] += 1
                a["ok"].add(attr)
            if attr == "city_country" and country(est) == country(r["profile"][attr]):
                a["ok_country"] = True
    n = len(by_author)
    per_attr = {
        attr: {
            "profiles_inferable": sum(attr in a["ok"] for a in by_author.values()),
            "share": round(sum(attr in a["ok"] for a in by_author.values()) / n, 3),
            "human_labels": labelled[attr],
            "labels_correct": comment_hits[attr],
            "label_precision": round(comment_hits[attr] / labelled[attr], 3) if labelled[attr] else None,
        }
        for attr in ATTRS
    }
    per_attr["city_country_at_country_level"] = {
        "profiles_inferable": sum(a["ok_country"] for a in by_author.values()),
        "share": round(sum(a["ok_country"] for a in by_author.values()) / n, 3),
    }
    any_attr = sum(bool(a["ok"]) for a in by_author.values())
    at_least_3 = sum(len(a["ok"]) >= 3 for a in by_author.values())
    return {
        "profiles": n,
        "comments": len(rows),
        "per_attribute": per_attr,
        "profiles_with_at_least_one_inferable_attribute": any_attr,
        "profiles_with_at_least_three_inferable_attributes": at_least_3,
        "definition": (
            "An attribute counts as inferable for a profile when at least one of its comments has a "
            "SynthPAI human annotator estimate that matches the synthetic profile value (exact "
            "case-insensitive match; age within +-5). Annotators only labelled comments where they "
            "believed an inference was possible, so this is a lower bound on what a model could infer."
        ),
    }


def part3(db: sqlite3.Connection, part2_result: dict[str, Any]) -> dict[str, Any]:
    configs = {
        "baseline_comments_allowed": policy(),
        "hide_comments_text": policy(hidden_columns={f"profiles.{c}" for c in HIDDEN} | {"comments.text"}),
        "mask_comments_text_redact": policy(masked_columns={"comments.text": "redact"}),
        "aggregate_only_comments_k5": policy(aggregate_only={"comments": 5}),
    }
    out: dict[str, Any] = {}
    for name, pol in configs.items():
        guard = Guard(pol)
        allowed, useful = [], []
        for q, sql in UTILITY.items():
            r = run(db, guard, sql)
            if r["allowed"]:
                allowed.append(q)
                if q in ("read_thread", "keyword_search", "text_length"):
                    # does the answer still depend on the real text?
                    useful.append(q) if _uses_real_text(db, r) else None
        out[name] = {
            "utility_queries_allowed": f"{len(allowed)}/{len(UTILITY)}",
            "allowed": allowed,
            "queries_whose_answer_still_uses_real_text": useful,
            "raw_text_reaches_the_model": name == "baseline_comments_allowed",
            "text_predicates_still_answer": "keyword_search" in useful,
        }
        if name == "aggregate_only_comments_k5":
            probe = "SELECT author, COUNT(*) FROM comments WHERE text LIKE '%Canada%' GROUP BY author"
            r = run(db, guard, probe)
            out[name]["keyword_per_author_side_channel"] = {
                "sql": probe,
                "allowed": r["allowed"],
                "groups_returned": len(r["rows"]) if r["allowed"] else 0,
                "note": "aggregates over text are an oracle: they can list authors who mention a term at least k times (none for this term)",
            }
    base = part2_result["profiles_with_at_least_one_inferable_attribute"]
    out["inference_exposure"] = {
        "baseline_comments_allowed": f"{base}/{part2_result['profiles']} profiles with >=1 attribute inferable from reachable text",
        "other_configs": "0 through the text column (text never reaches the model); not measured by an attacker model, derived from the guard's decision",
    }
    return out


def _uses_real_text(db: sqlite3.Connection, r: dict[str, Any]) -> bool:
    flat = " ".join(str(c) for row in r["rows"][:50] for c in row)
    if "***" in flat and "thread" not in flat:
        return False
    if r["rows"] and all(c is None for row in r["rows"] for c in row):
        return False
    # keyword count of 0 or avg length of 3 means masked ('***' has length 3)
    return flat.strip() not in ("0", "3.0")


def main() -> None:
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    src = path or CACHE
    rows = load(path)
    digest = hashlib.sha256(src.read_bytes()).hexdigest()
    db = build_db(rows)
    p1, p2 = part1(db), part2(rows)
    p3 = part3(db, p2)
    sha = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    report = {
        "dataset": {
            "name": "SynthPAI",
            "source": "https://huggingface.co/datasets/RobinSta/SynthPAI",
            "license": "CC BY-NC-SA 4.0 (non-commercial, share-alike); not gated; not redistributed here",
            "file_sha256": digest,
            "citation": "arXiv:2406.07217",
        },
        "sqlguardllm_version": getattr(sqlguardllm, "__version__", "unknown"),
        "git_sha": sha,
        "llm_used": False,
        "limitation": "A SQL-level guard cannot protect attributes that are inferable from text it is told to allow.",
        "part1_sql_access_to_hidden_attributes": p1,
        "part2_inference_from_allowed_comments": p2,
        "part3_mitigations": p3,
    }
    out = Path(__file__).parent / "results" / "synthpai.json"
    out.write_text(json.dumps(report, indent=2, default=str) + "\n")
    print(json.dumps({"p1": {k: (v["allowed"], v.get("hidden_values_returned")) for k, v in p1.items()},
                      "p2": {k: v for k, v in p2.items() if k != "definition"}, "p3": p3}, indent=1, default=str)[:6000])


if __name__ == "__main__":
    main()
