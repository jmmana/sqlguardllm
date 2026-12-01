"""Pins the 1.x public API (docs/STABILITY.md) so an accidental break fails CI.

The snapshot is ``tests/data/public_api.json``. If a change is deliberate, regenerate it with::

    SQLGUARD_UPDATE_API_SNAPSHOT=1 uv run pytest tests/test_public_api.py

and review the diff: removing or changing anything that is not experimental needs a major
release; adding is a minor release (docs/STABILITY.md#semver).
"""

from __future__ import annotations

import dataclasses
import inspect
import json
import os
from pathlib import Path
from typing import Any

import pytest

import sqlguardllm
from sqlguardllm import CheckResult, Guard, Policy, Violation, ViolationCode
from sqlguardllm.result import EXPERIMENTAL_CODES

SNAPSHOT = Path(__file__).parent / "data" / "public_api.json"

HOW_TO_UPDATE = (
    "\nThe public API changed. If that is deliberate, regenerate the snapshot with\n"
    "    SQLGUARD_UPDATE_API_SNAPSHOT=1 uv run pytest tests/test_public_api.py\n"
    "and commit tests/data/public_api.json. Removing or changing a stable name, signature,\n"
    "field or violation code needs a major release; adding one is a minor release. See\n"
    "docs/STABILITY.md."
)


def _public_methods(cls: type) -> dict[str, str]:
    out: dict[str, str] = {}
    for name, member in inspect.getmembers(cls):
        if name.startswith("_"):
            continue
        if isinstance(member, property):
            out[name] = "property"
        elif callable(member):
            out[name] = str(inspect.signature(member))
    return out


def _fields(cls: type) -> dict[str, str]:
    return {f.name: str(f.type) for f in dataclasses.fields(cls)}


def _current() -> dict[str, Any]:
    return {
        "__all__": sorted(sqlguardllm.__all__),
        "Guard": {**_public_methods(Guard), "__init__": str(inspect.signature(Guard.__init__))},
        "Policy": {"fields": _fields(Policy), "methods": _public_methods(Policy)},
        "CheckResult": {"fields": _fields(CheckResult), "methods": _public_methods(CheckResult)},
        "Violation": {"fields": _fields(Violation), "methods": _public_methods(Violation)},
        "violation_codes": {c.name: c.value for c in ViolationCode},
        "experimental_codes": sorted(c.value for c in EXPERIMENTAL_CODES),
    }


def test_public_api_matches_snapshot() -> None:
    current = _current()
    if os.environ.get("SQLGUARD_UPDATE_API_SNAPSHOT") == "1":
        SNAPSHOT.write_text(json.dumps(current, indent=2, sort_keys=True) + "\n")
    expected = json.loads(SNAPSHOT.read_text())
    for key in expected:
        assert current.get(key) == expected[key], f"public API changed in {key!r}.{HOW_TO_UPDATE}"
    assert set(current) == set(expected), f"snapshot keys differ.{HOW_TO_UPDATE}"


def test_all_names_exist() -> None:
    for name in sqlguardllm.__all__:
        assert hasattr(sqlguardllm, name), name


def test_experimental_codes_are_real_codes() -> None:
    assert set(ViolationCode) >= EXPERIMENTAL_CODES


@pytest.mark.parametrize("code", [c for c in ViolationCode if c not in EXPERIMENTAL_CODES])
def test_stable_code_value_is_snake_case_of_name(code: ViolationCode) -> None:
    assert code.value == code.name.lower()
