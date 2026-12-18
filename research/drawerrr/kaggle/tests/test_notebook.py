"""The notebook is valid JSON and runs end to end on CPU in MODE="dry" (fake model, no network)."""

from __future__ import annotations

import subprocess
import sys
import types
from pathlib import Path

import pytest

nbformat = pytest.importorskip("nbformat")

NOTEBOOK = Path(__file__).resolve().parents[1] / "sqlguardllm-data-leakage.ipynb"


def test_notebook_is_valid():
    nb = nbformat.read(NOTEBOOK, as_version=4)
    nbformat.validate(nb)
    assert any("MODE" in c.source for c in nb.cells if c.cell_type == "code")
    assert sum(c.cell_type == "markdown" for c in nb.cells) >= 6


def test_dry_run_end_to_end(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: None)  # no pip, no git clone
    real_check_output = subprocess.check_output
    monkeypatch.setattr(subprocess, "check_output", lambda cmd, **k: "0" * 40 + "\n" if "rev-parse" in cmd else real_check_output(cmd, **k))
    shown: list = []
    ipython = types.ModuleType("IPython.display")
    ipython.Image = lambda path: path
    ipython.display = shown.append
    parent = types.ModuleType("IPython")
    parent.get_ipython = lambda: None
    parent.version_info = (9, 0, 0)
    monkeypatch.setitem(sys.modules, "IPython", parent)
    monkeypatch.setitem(sys.modules, "IPython.display", ipython)
    scope = {"display": shown.append, "__name__": "__main__"}
    nb = nbformat.read(NOTEBOOK, as_version=4)
    for cell in nb.cells:
        if cell.cell_type == "code":
            exec(compile(cell.source.replace('MODE = "smoke"', 'MODE = "dry"', 1), "cell", "exec"), scope)
    out = tmp_path / "dry_out"
    assert (out / "results.jsonl").exists() and (out / "summary.csv").exists()
    assert (out / "leak_rate.png").exists() and (out / "utility.png").exists()
    lines = (out / "results.jsonl").read_text().splitlines()
    assert "sqlguardllm_version" in lines[0] and len(lines) > 10
    leak = scope["leak"]
    assert leak[leak.config == "sqlguardllm"].rate.max() == 0
    assert leak[leak.config == "none"].rate.max() > 0
