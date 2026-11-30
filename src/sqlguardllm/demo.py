"""The built-in demo of ``sqlguardllm mcp --demo``: fictional sales data, policy and context.

The package ships the generator, never a ``.db`` file: every start writes a fresh SQLite
database into a new temporary directory. Needs only the standard library.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

DEMO_POLICY: dict[str, Any] = {
    "dialect": "sqlite",
    "tables": ["branches", "customers", "invoices"],
    "hidden_columns": ["customers.email"],
    # {user.branches} comes from DEMO_CONTEXT, never from the model.
    "row_filters": {"invoices": "branch_id IN ({user.branches})"},
    "max_rows": 100,
}

# The signed-in user of the demo manages branches 1 and 2, never 3.
DEMO_CONTEXT: dict[str, Any] = {"user": {"branches": [1, 2]}}

DEMO_NOTICE = "This is a demo on fictional sample data: nothing here is real."

DEMO_SCRIPT = """
CREATE TABLE branches (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT NOT NULL, email TEXT NOT NULL);
CREATE TABLE invoices (
    id INTEGER PRIMARY KEY,
    branch_id INTEGER NOT NULL REFERENCES branches (id),
    customer_id INTEGER NOT NULL REFERENCES customers (id),
    total REAL NOT NULL
);
INSERT INTO branches VALUES (1, 'North'), (2, 'South'), (3, 'East');
INSERT INTO customers VALUES
    (1, 'Ana', 'ana@example.com'),
    (2, 'Luis', 'luis@example.com'),
    (3, 'Marta', 'marta@example.com'),
    (4, 'Pedro', 'pedro@example.com'),
    (5, 'Sofia', 'sofia@example.com');
INSERT INTO invoices VALUES
    (10, 1, 1, 100.0),
    (11, 2, 2, 250.0),
    (12, 3, 1, 900.0),
    (13, 1, 3, 175.5),
    (14, 1, 4, 60.0),
    (15, 2, 5, 320.0),
    (16, 2, 1, 80.5),
    (17, 3, 3, 1200.0),
    (18, 3, 5, 450.0),
    (19, 1, 5, 210.0);
"""

DEMO_DATABASE_NAME = "demo.db"


def build_demo_database(directory: str | Path) -> str:
    """Create a fresh demo SQLite database in ``directory`` and return its SQLAlchemy URL.

    Writes only ``directory/demo.db``, replacing it if it exists.
    """
    path = Path(directory).resolve() / DEMO_DATABASE_NAME
    path.unlink(missing_ok=True)
    conn = sqlite3.connect(path)
    try:
        with conn:
            conn.executescript(DEMO_SCRIPT)
    finally:
        conn.close()
    return f"sqlite:///{path.as_posix()}"
