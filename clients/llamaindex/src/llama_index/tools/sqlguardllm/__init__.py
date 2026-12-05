"""LlamaIndex integrations for sqlguardllm: a guarded SQLDatabase and a tool spec."""

from llama_index.tools.sqlguardllm.base import (
    GuardedSQLDatabase,
    QueryRefused,
    SQLGuardToolSpec,
)

__version__ = "0.1.0a1"

__all__ = ["GuardedSQLDatabase", "QueryRefused", "SQLGuardToolSpec", "__version__"]
