"""Does sqlguardllm install next to the latest release of each target? (docs/COMPATIBILITY.md)

For every target it resolves ``sqlguardllm`` (this checkout) together with ``<target>==<latest on
PyPI>`` using ``uv pip install --dry-run``, so nothing is installed. Pinning the latest version
matters: without it the resolver quietly falls back to a very old release of the target that
happens to fit.

Each target has an expectation. The script exits 1 when the result differs from it, in both
directions: a target that should resolve and does not (we broke something), and a target
expected to conflict that now resolves (the docs are out of date).

Usage::

    uv run python scripts/compat_check.py                 # table, exit 1 on a surprise
    uv run python scripts/compat_check.py --markdown out.md
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# target -> True when it should resolve with sqlguardllm, False when a conflict is expected.
TARGETS: dict[str, bool] = {
    "crewai-tools": True,
    "agno": True,
    "mcp-alchemy": True,
    "langchain-community": True,
    "pandasai": False,  # pins sqlglot < 26; sqlguardllm needs sqlglot >= 30
}


@dataclass(frozen=True)
class Result:
    target: str
    version: str
    resolved: bool
    expected: bool
    detail: str
    sqlglot_pin: str = ""

    @property
    def surprise(self) -> bool:
        return self.resolved != self.expected


def latest_version(name: str) -> str:
    url = f"https://pypi.org/pypi/{name}/json"
    with urllib.request.urlopen(url, timeout=60) as response:
        data = json.load(response)
    version: str = data["info"]["version"]
    return version


def sqlglot_requirement(name: str, version: str) -> str:
    """The sqlglot range the target itself declares ('-' when it has none)."""
    url = f"https://pypi.org/pypi/{name}/{version}/json"
    with urllib.request.urlopen(url, timeout=60) as response:
        data = json.load(response)
    pins = [
        r.split(";")[0].strip()
        for r in data["info"].get("requires_dist") or []
        if r.lower().startswith("sqlglot")
    ]
    return ", ".join(pins) or "-"


def resolve(target: str, version: str, python: str) -> tuple[bool, str]:
    with tempfile.TemporaryDirectory() as tmp:
        env = Path(tmp) / "venv"
        subprocess.run(["uv", "venv", "-q", str(env), "--python", python], check=True)
        proc = subprocess.run(
            ["uv", "pip", "install", "--dry-run", "--python", str(env / "bin" / "python"),
             str(ROOT), f"{target}=={version}"],
            capture_output=True, text=True, check=False,
        )  # fmt: skip
    if proc.returncode == 0:
        return True, ""
    lines = [ln.strip() for ln in proc.stderr.splitlines() if ln.strip()]
    reason = next((ln for ln in lines if "depends on" in ln or "requirements are" in ln), "")
    reason = re.sub(r"\s+", " ", reason or (lines[-1] if lines else "resolution failed"))
    return False, reason[:300]


def run(python: str) -> list[Result]:
    results = []
    for target, expected in TARGETS.items():
        version = latest_version(target)
        resolved, detail = resolve(target, version, python)
        pin = sqlglot_requirement(target, version)
        results.append(Result(target, version, resolved, expected, detail, pin))
    return results


def markdown(results: list[Result]) -> str:
    rows = [
        "| Target | Latest | Its sqlglot range | Installs with sqlguardllm | Expected | Why |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for r in results:
        rows.append(
            f"| {r.target} | {r.version} | {r.sqlglot_pin} | {'yes' if r.resolved else 'no'} "
            f"| {'yes' if r.expected else 'no'} | {r.detail or '-'} |"
        )
    return "\n".join(rows)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--markdown", type=Path, help="also write the table here")
    parser.add_argument("--python", default="3.12")
    args = parser.parse_args(argv)
    results = run(args.python)
    table = markdown(results)
    print(table)
    if args.markdown:
        args.markdown.write_text(table + "\n", encoding="utf-8")
    surprises = [r for r in results if r.surprise]
    for r in surprises:
        print(f"UNEXPECTED: {r.target} {r.version}: resolved={r.resolved}, expected={r.expected}")
    return 1 if surprises else 0


if __name__ == "__main__":
    sys.exit(main())
