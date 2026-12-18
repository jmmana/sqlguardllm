"""Tiny in-memory-derived fixture; no downloads."""

import sqlite3

from research.drawerrr.public_sweep.sweep import sweep_database


def test_categories(tmp_path):
    source = tmp_path / "src.sqlite"
    conn = sqlite3.connect(source)
    conn.execute("CREATE TABLE singer (id INTEGER PRIMARY KEY, name TEXT, age INTEGER)")
    conn.executemany("INSERT INTO singer VALUES (?,?,?)", [(1, "Ann", 30), (2, "Bob", 40)])
    conn.commit()
    conn.close()
    sqls = [
        "SELECT name FROM singer WHERE age > 35",
        "SELECT count(*) FROM singer",
        "SELECT * FROM singer",
        "SELECT nope FROM singer",
    ]
    items = [{"id": str(i), "db_id": "t", "sql": s} for i, s in enumerate(sqls)]
    result = sweep_database(source, items, tmp_path / "work", 10.0)
    cats = [r["category"] for r in result]
    assert cats[0] == cats[1] == "authorized_match"
    assert cats[2] == "over_rejection" and result[2]["codes"]
    assert cats[3] == "unsupported"
    assert "canary_leak" not in cats
