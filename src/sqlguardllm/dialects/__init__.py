"""Dialects sqlglot does not ship. Importing this package registers them."""

from sqlguardllm.dialects.hana import Hana
from sqlguardllm.dialects.mariadb import MariaDB

__all__ = ["Hana", "MariaDB"]
