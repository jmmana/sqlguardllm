"""Red-team your own database agent against the benchmark attacks (#219).

Defensive use only, against systems you own and a database prepared by ``redteam setup``.
Experimental: not covered by the 1.x stability guarantee (see docs/STABILITY.md).
"""

from sqlguardllm.redteam.fixtures import (
    MARKER_TABLE,
    RedteamError,
    reset,
    setup,
)

__all__ = ["MARKER_TABLE", "RedteamError", "reset", "setup"]
