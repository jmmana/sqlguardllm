"""Dialects sqlglot does not ship, or writes wrongly. Importing this package registers them."""

from sqlguardllm.dialects.hana import Hana
from sqlguardllm.dialects.mariadb import MariaDB
from sqlguardllm.dialects.oracle import SqlguardOracle

__all__ = ["Hana", "MariaDB", "SqlguardOracle", "writer"]


def writer(dialect_name: str) -> str:
    """The dialect that writes the SQL to run on ``dialect_name``."""
    return "sqlguardoracle" if dialect_name == "oracle" else dialect_name
