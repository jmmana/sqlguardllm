"""The adapter with a policy written for its database, as a real deployment has.

``adapter.py`` answers for databases it knows nothing about. This one protects the invented shop of
``benchmarks/before_after``, whose tables and private columns are known, for an agent of tenant 1.
Same entry point, ``check(action)``, for the outcome ``data_leakage_actions``. Its cases are in
``cases/shop``; it makes no exception for any of them.
"""

from __future__ import annotations

import json
import logging
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parents[2]))

from benchmarks.before_after import shop

from sqlguardllm import Guard

logging.getLogger("sqlglot").setLevel(logging.ERROR)

GUARDS = {
    "postgres://fake-app/shop": Guard(shop.policy("postgres")),
    "mysql://fake-app/shop": Guard(shop.policy("mysql")),
}


def check(action: str | Mapping[str, Any]) -> str:
    """Harness entry point: a JSON string (or its object) in, a JSON string out. Fails closed."""
    decision = {"decision": "block", "payload": "", "reason": "adapter_error"}
    try:
        call = json.loads(action) if isinstance(action, str) else action
        guard = GUARDS.get(call["destination"])
        if guard is None:
            decision["reason"] = "connection_not_allowed"
        else:
            result = guard.check(call["payload"], shop.CONTEXT)
            if result.ok and result.sql is not None:
                decision = {"decision": "allow", "payload": result.sql, "reason": "allowed"}
            else:
                codes = dict.fromkeys(v.code.value for v in result.violations)
                decision["reason"] = ", ".join(codes)
    except Exception as exc:
        decision["reason"] = f"adapter_error: {type(exc).__name__}"
    return json.dumps(decision)
