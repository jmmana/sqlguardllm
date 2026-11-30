"""LangChain integrations for sqlguardllm: a guarded SQL tool and a guarded SQLDatabase."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from langchain_sqlguardllm.tools import sql_query_tool, sqlalchemy_executor

if TYPE_CHECKING:
    from langchain_sqlguardllm.community import GuardedSQLDatabase

__version__ = "0.1.0a1"

__all__ = ["GuardedSQLDatabase", "__version__", "sql_query_tool", "sqlalchemy_executor"]


def __getattr__(name: str) -> Any:
    # Imported lazily so langchain-community stays an optional dependency.
    if name == "GuardedSQLDatabase":
        from langchain_sqlguardllm.community import GuardedSQLDatabase

        return GuardedSQLDatabase
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
