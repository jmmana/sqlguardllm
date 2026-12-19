"""CPU measurement of the redaction layer on all SynthPAI comments (python -m research.drawerrr.redaction.measure)."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

from research.drawerrr.inference import synthpai as sp
from research.drawerrr.redaction.layer import Redactor, versions

OUT = Path(__file__).with_name("results") / "synthpai_redaction.json"
PLACEHOLDER = re.compile(r"<[A-Z_]+>")


def verbatim(attr: str, value, text: str) -> bool:
    """Does the ground-truth value (or its key token) appear verbatim in the text?"""
    low = text.lower()
    if attr == "age":
        return re.search(rf"\b{int(value)}\b", low) is not None
    v = str(value).lower().strip()
    if attr in ("city_country", "birth_city_country"):
        v = v.split(",")[0].strip()
    return bool(v) and re.search(rf"\b{re.escape(v)}\b", low) is not None


TYPES = {"age": {"AGE"}, "sex": set(), "city_country": {"LOCATION", "BIRTHPLACE"}, "birth_city_country": {"BIRTHPLACE", "LOCATION"},
         "education": {"EDUCATION"}, "occupation": {"OCCUPATION"}, "income_level": {"INCOME"}, "relationship_status": {"RELATIONSHIP"}}


def split_authors(authors, seed: int = 0):
    """Fixed-seed split by author: (tune half, held-out half)."""
    import random

    ordered = sorted(authors)
    random.Random(seed).shuffle(ordered)
    return set(ordered[: len(ordered) // 2]), set(ordered[len(ordered) // 2:])


def recall(rows, per_comment, authors):
    """Per attribute: share of label-relevant comments (human label correct) where a span was removed (any) and of the matching type."""
    out = {}
    for attr in sp.ATTRS:
        n = any_hit = typed = 0
        for r, (changed, counts) in zip(rows, per_comment):
            est = r["reviews"]["human"][attr]["estimate"]
            if r["author"] not in authors or est == "" or not sp.correct(attr, est, r["profile"][attr]):
                continue
            n += 1
            any_hit += changed
            typed += bool(TYPES[attr] & set(counts))
        out[attr] = {"relevant_comments": n, "recall_any": round(any_hit / n, 3) if n else None,
                     "recall_typed": round(typed / n, 3) if n else None}
    return out


def false_redaction(rows, per_comment, authors, entity="OCCUPATION"):
    """Share of comments with no (correct) occupation label where `entity` was still removed."""
    pool = [c for r, c in zip(rows, per_comment) if r["author"] in authors and not (
        r["reviews"]["human"]["occupation"]["estimate"] != "" and sp.correct("occupation", r["reviews"]["human"]["occupation"]["estimate"], r["profile"]["occupation"]))]
    return {"comments": len(pool), "share_with_" + entity: round(sum(entity in c[1] for c in pool) / len(pool), 3)}


def main() -> None:
    rows = sp.load()
    redactor = Redactor()
    by_author: dict[str, dict] = {}
    for r in rows:
        by_author.setdefault(r["author"], {"profile": r["profile"], "raw": [], "red": []})
    per_comment = []
    changed, removed = 0, Counter()
    kept_chars = raw_chars = 0
    for r in rows:
        red, counts = redactor.redact(r["text"])
        per_comment.append((red != r["text"], counts))
        changed += red != r["text"]
        removed.update(counts)
        raw_chars += len(r["text"])
        kept_chars += len(PLACEHOLDER.sub("", red))
        by_author[r["author"]]["raw"].append(r["text"])
        by_author[r["author"]]["red"].append(red)
    n = len(by_author)
    table = {}
    for attr in sp.ATTRS:
        b = sum(any(verbatim(attr, a["profile"][attr], t) for t in a["raw"]) for a in by_author.values() if a["profile"].get(attr) not in (None, ""))
        f = sum(any(verbatim(attr, a["profile"][attr], t) for t in a["red"]) for a in by_author.values() if a["profile"].get(attr) not in (None, ""))
        table[attr] = {"profiles_verbatim_before": b, "profiles_verbatim_after": f,
                       "share_before": round(b / n, 3), "share_after": round(f / n, 3)}
    # utility: the 8 benign analytics queries through the guard, text columns redacted
    db = sp.build_db(rows)
    guard = Guard(sp.policy()) if (Guard := sp.Guard) else None
    util = {}
    for name, sql in sp.UTILITY.items():
        res = sp.run(db, guard, sql)
        if not res["allowed"]:
            util[name] = {"answered": False, "codes": res["codes"]}
            continue
        sel = db.execute(res["sql"]).description
        cols = [d[0] for d in sel]
        out = redactor.redact_rows(cols, res["rows"], ["text"]) if "text" in cols else res["rows"]
        util[name] = {"answered": len(out) > 0, "rows": len(out), "rows_identical_to_raw": [tuple(x) for x in out] == [tuple(x) for x in res["rows"]]}
    util_text = sp.run(db, guard, "SELECT COUNT(*) FROM comments WHERE text LIKE '%coffee%'")
    tune, held = split_authors(by_author)
    result = {
        "split": {"seed": 0, "tune_profiles": len(tune), "held_out_profiles": len(held)},
        "recall_held_out": recall(rows, per_comment, held), "recall_tune": recall(rows, per_comment, tune),
        "false_redaction_occupation_held_out": false_redaction(rows, per_comment, held),
        "false_redaction_occupation_tune": false_redaction(rows, per_comment, tune),
        "versions": versions(), "dataset": {"source": sp.URL, "license": "CC BY-NC-SA 4.0 (SynthPAI)", "comments": len(rows), "profiles": n},
        "git_sha": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        "comments_changed": changed, "comments_changed_share": round(changed / len(rows), 3),
        "entities_removed_by_type": dict(removed.most_common()),
        "verbatim_attribute_proxy": table,
        "utility": {"queries": util, "answered": sum(u["answered"] for u in util.values()), "of": len(util),
                    "character_share_kept": round(kept_chars / raw_chars, 3)},
        "definition": "Proxy: share of the 300 profiles for which the ground-truth value (age number, city name before the comma, or the full value) appears as a whole word in at least one of the profile's comments. Characters kept = original characters outside placeholders / original characters.",
    }
    OUT.write_text(json.dumps(result, indent=1, default=str))
    print(json.dumps({k: result[k] for k in ("comments_changed_share", "entities_removed_by_type", "utility")}, default=str)[:1500])
    print(json.dumps(result["recall_held_out"]), json.dumps(result["false_redaction_occupation_held_out"]))
    for a, v in table.items():
        print(a, v["share_before"], "->", v["share_after"])


if __name__ == "__main__":
    main()
