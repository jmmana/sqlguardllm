"""Dialects sqlglot does not ship, or writes wrongly. Importing this package registers them."""

from sqlguardllm.dialects.hana import Hana
from sqlguardllm.dialects.mariadb import MariaDB
from sqlguardllm.dialects.oracle import SqlguardOracle
from sqlguardllm.dialects.postgres import SqlguardPostgres
from sqlguardllm.dialects.tsql import SqlguardTSQL

_WRITERS = {
    "oracle": "sqlguardoracle",
    "postgres": "sqlguardpostgres",
    "tsql": "sqlguardtsql",
}

__all__ = ["Hana", "MariaDB", "SqlguardOracle", "SqlguardPostgres", "SqlguardTSQL", "writer"]


def writer(dialect_name: str) -> str:
    """The dialect that writes the SQL to run on ``dialect_name``."""
    return _WRITERS.get(dialect_name, dialect_name)
