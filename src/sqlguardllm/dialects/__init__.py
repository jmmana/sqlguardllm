"""Dialects sqlglot does not ship. Importing this package registers them."""

from sqlguardllm.dialects.hana import Hana

__all__ = ["Hana"]
