"""MariaDB: sqlglot's MySQL dialect, with the SQL that MariaDB reads differently.

sqlglot has no MariaDB dialect. Checked against MariaDB 11.8.
"""

from __future__ import annotations

from typing import Any, ClassVar

from sqlglot import exp
from sqlglot.dialects.mysql import MySQL
from sqlglot.generators.mysql import MySQLGenerator
from sqlglot.parsers.mysql import MySQLParser


def _regexp(generator: Any, node: exp.RegexpLike) -> str:
    """``a REGEXP b``: MariaDB has no ``REGEXP_LIKE``."""
    if node.args.get("flag"):
        return str(generator.function_fallback_sql(node))
    return f"({generator.sql(node, 'this')} REGEXP {generator.sql(node, 'expression')})"


def _json_text(generator: Any, node: exp.JSONExtractScalar) -> str:
    """``JSON_UNQUOTE(JSON_EXTRACT(a, b))``: MariaDB has no ``->>``."""
    path = generator.sql(node, "expression")
    return f"JSON_UNQUOTE(JSON_EXTRACT({generator.sql(node, 'this')}, {path}))"


class MariaDB(MySQL):
    """MariaDB, in its default SQL mode."""

    class Parser(MySQLParser):
        def _parse_version(self) -> Any:
            # FOR SYSTEM_TIME reads rows that were changed or deleted, which the policy can't see.
            version = super()._parse_version()
            if version is not None:
                self.raise_error("FOR SYSTEM_TIME is not supported")
            return version

    class Generator(MySQLGenerator):
        TRANSFORMS: ClassVar = {
            **MySQLGenerator.TRANSFORMS,
            exp.RegexpLike: _regexp,
            exp.JSONExtractScalar: _json_text,
        }
