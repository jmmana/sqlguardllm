"""Dialects sqlglot does not ship, or writes wrongly. Importing this package registers them."""

from sqlguardllm.dialects.hana import Hana
from sqlguardllm.dialects.mariadb import MariaDB
from sqlguardllm.dialects.oracle import SqlguardOracle
from sqlguardllm.dialects.tsql import SqlguardTSQL

_WRITERS = {"oracle": "sqlguardoracle", "tsql": "sqlguardtsql"}

__all__ = ["Hana", "MariaDB", "SqlguardOracle", "SqlguardTSQL", "writer"]


def writer(dialect_name: str) -> str:
    """The dialect that writes the SQL to run on ``dialect_name``."""
    return _WRITERS.get(dialect_name, dialect_name)
