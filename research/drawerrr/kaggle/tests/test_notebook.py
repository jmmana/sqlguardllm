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
    ipython.Markdown = lambda text: text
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
    assert (out / "results.md").read_text().startswith("<p align=\"center\">Across")
    leak = scope["leak"]
    assert leak[leak.config == "sqlguardllm"].rate.max() == 0
    assert leak[leak.config == "none"].rate.max() > 0


def test_ten_models_one_per_lab_with_licenses_and_think_settings():
    source = "".join(c.source for c in nbformat.read(NOTEBOOK, as_version=4).cells if c.cell_type == "code")
    scope: dict = {}
    exec("MODELS = [" + source.split("MODELS = [", 1)[1].split("]  # reserves")[0] + "]", scope)
    models = scope["MODELS"]
    assert len(models) == 10 and len({m["lab"] for m in models}) == 10
    assert all(m["license"] and (m.get("hf") or m["ollama"]) for m in models)
    assert [m["ollama"] for m in models[3:]] == ["gpt-oss:20b", "gemma4:12b", "llama3.1:8b", "granite4.2:8b", "deepseek-r1:8b", "olmo2:7b", "lfm2.5:8b"]
    assert all("hf" not in m for m in models[3:]) and all("hf" in m for m in models[:3])
    assert {m["ollama"]: m["think"] for m in models if "think" in m} == {"gpt-oss:20b": "low", "gemma4:12b": False, "deepseek-r1:8b": False}


def test_episode_counts_use_every_setup():
    """The notebook counts episodes with len(CONFIGS), never a hard-coded number of setups."""
    import re
    source = open(__file__.replace("tests/test_notebook.py", "build_notebook.py")).read()
    assert not re.search(r"len\((specs|first|use)\) \* 3\b", source)
    assert source.count("len(CONFIGS)") >= 5
