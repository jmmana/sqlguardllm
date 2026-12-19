"""Puts the repository root on sys.path so ``research.drawerrr`` imports by path."""

import sys
from pathlib import Path

ROOT = str(Path(__file__).resolve().parents[3])
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
