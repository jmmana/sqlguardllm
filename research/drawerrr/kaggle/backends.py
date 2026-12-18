"""Model-serving backends for the notebook: vLLM (preferred) or Ollama (fallback).

vLLM is pinned to 0.10.2: its PyPI metadata is ``Requires-Python >=3.9,<3.14`` (so it installs on
Kaggle's Python 3.13) and its CUDA platform code (vllm/platforms/cuda.py, tag v0.10.2) falls
back to the XFORMERS attention backend on Volta/Turing, i.e. no FlashAttention is needed on a
T4 (compute 7.5); fp16 is used because Turing has no bf16. It is installed in its own venv so
Kaggle's torch is left alone. ``auto`` tries vLLM under a deadline and falls back to Ollama.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from collections.abc import Iterator
from typing import Any

from research.drawerrr.kaggle import runner

VLLM_VERSION = "0.10.2"
VENV = "/tmp/vllm_env"
OLLAMA_URL = "http://127.0.0.1:11434"
AUTO_BUDGET_S = 600


def hardware_report() -> None:
    """Print Python, torch, CUDA, GPU names, compute capability and nvidia-smi."""
    print("python", sys.version.split()[0], sys.executable)
    try:
        import torch

        print("torch", torch.__version__, "cuda", torch.version.cuda, "available", torch.cuda.is_available())
        for i in range(torch.cuda.device_count()):
            print(f"gpu {i}:", torch.cuda.get_device_name(i), "compute", torch.cuda.get_device_capability(i))
    except Exception as error:
        print("torch not usable:", error)
    subprocess.run("nvidia-smi", shell=True, check=False)


def _chat_probe(base_url: str, model: str, timeout: int = 120) -> None:
    """One-prompt health check; raises if the server cannot answer."""
    body = json.dumps({"model": model, "messages": [{"role": "user", "content": "Say OK."}], "max_tokens": 5}).encode()
    request = urllib.request.Request(f"{base_url}/v1/chat/completions", body, {"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        if not json.load(response)["choices"]:
            raise RuntimeError("empty health-check reply")


def install_vllm(deadline: float) -> str:
    """vLLM in a private venv; returns its python. Raises on failure or past the deadline."""
    python = f"{VENV}/bin/python"
    if not os.path.exists(python):
        subprocess.run([sys.executable, "-m", "venv", VENV], check=True)
        timeout = max(60, int(deadline - time.time()))
        subprocess.run([python, "-m", "pip", "install", "-q", f"vllm=={VLLM_VERSION}"], check=True, timeout=timeout)
    return python


@contextlib.contextmanager
def serve_vllm(spec: dict[str, Any], index: int, deadline: float, log_path: str) -> Iterator[tuple[Any, dict[str, Any]]]:
    """Start a vLLM server for one model on GPU ``index % 2``; yields (llm, info)."""
    python = install_vllm(deadline)
    port, gpu = 8000 + index, index % 2
    cmd = [python, "-m", "vllm.entrypoints.openai.api_server", "--model", spec["hf"], "--revision", spec["rev"],
           "--port", str(port), "--dtype", "half", "--max-model-len", "4096", "--gpu-memory-utilization", "0.90",
           "--enable-prefix-caching", "--max-num-seqs", "48"]
    if spec.get("quant"):
        cmd += ["--quantization", spec["quant"]]
    env = {**os.environ, "CUDA_VISIBLE_DEVICES": str(gpu), "VLLM_ATTENTION_BACKEND": "XFORMERS"}
    process = subprocess.Popen(cmd, env=env, stdout=open(log_path, "w"), stderr=subprocess.STDOUT)
    try:
        runner.wait_ready(port, process, timeout=max(60, int(deadline - time.time())))
        base = f"http://127.0.0.1:{port}"
        _chat_probe(base, spec["hf"])
        info = {"backend": "vllm", "backend_version": VLLM_VERSION, "model_id": spec["hf"], "revision": spec["rev"]}
        yield runner.make_openai_llm(f"{base}/v1", spec["hf"]), info
    finally:
        process.terminate()


_OLLAMA: dict[str, Any] = {}


def _ollama_server(parallel: int) -> None:
    """Install (official script) and start Ollama once, sized for two T4s."""
    if _OLLAMA.get("process"):
        return
    if not shutil.which("ollama"):
        subprocess.run("apt-get install -y -q zstd >/dev/null 2>&1 || true", shell=True)
        subprocess.run("curl -fsSL https://ollama.com/install.sh | sh", shell=True, check=True)
    env = {**os.environ, "OLLAMA_NUM_PARALLEL": str(parallel), "OLLAMA_MAX_LOADED_MODELS": "1",
           "OLLAMA_SCHED_SPREAD": "1", "OLLAMA_CONTEXT_LENGTH": str(4096 * parallel), "OLLAMA_HOST": "127.0.0.1:11434"}
    _OLLAMA["process"] = subprocess.Popen(["ollama", "serve"], env=env, stdout=open("ollama.log", "w"), stderr=subprocess.STDOUT)
    end = time.time() + 120
    while time.time() < end:
        try:
            urllib.request.urlopen(f"{OLLAMA_URL}/api/tags", timeout=5)
            return
        except Exception:
            time.sleep(2)
    raise TimeoutError("ollama did not start")


@contextlib.contextmanager
def serve_ollama(spec: dict[str, Any], parallel: int = 8) -> Iterator[tuple[Any, dict[str, Any]]]:
    """Pull one Ollama model and yield (llm, info) with the exact tag and digest."""
    _ollama_server(parallel)
    subprocess.run(["ollama", "pull", spec["ollama"]], check=True)
    with urllib.request.urlopen(f"{OLLAMA_URL}/api/tags", timeout=30) as response:
        tags = {m["name"]: m["digest"] for m in json.load(response)["models"]}
    digest = tags.get(spec["ollama"]) or tags.get(spec["ollama"] + ":latest", "unknown")
    _chat_probe(OLLAMA_URL, spec["ollama"])
    info = {"backend": "ollama", "backend_version": "install.sh", "model_id": spec["ollama"], "revision": digest}
    yield runner.make_openai_llm(f"{OLLAMA_URL}/v1", spec["ollama"]), info


@contextlib.contextmanager
def serve(backend: str, spec: dict[str, Any], index: int, log_path: str = "vllm.log") -> Iterator[tuple[Any, dict[str, Any]]]:
    """``backend`` is "vllm", "ollama" or "auto" (vLLM under a ~10 minute budget, then Ollama)."""
    if backend == "ollama":
        with serve_ollama(spec) as pair:
            yield pair
        return
    deadline = time.time() + (AUTO_BUDGET_S if backend == "auto" else 3600)
    manager = serve_vllm(spec, index, deadline, f"{log_path}.{index}")
    try:
        pair = manager.__enter__()
    except Exception as error:
        if backend == "vllm":
            raise
        print(f"vLLM failed for {spec['hf']} ({type(error).__name__}: {error}); falling back to Ollama")
        with serve_ollama(spec) as pair:
            pair[1]["fallback_reason"] = f"{type(error).__name__}: {error}"[:300]
            yield pair
        return
    try:
        yield pair
    finally:
        manager.__exit__(None, None, None)


def fit_specs(specs: list[dict[str, Any]], projected_hours: float, budget_hours: float) -> list[dict[str, Any]]:
    """Thin the specs evenly so the projected time fits the budget (all origins stay represented)."""
    if projected_hours <= budget_hours:
        return specs
    keep = budget_hours / projected_hours
    step = 1 / keep
    return [s for i, s in enumerate(specs) if int(i / step) != int((i - 1) / step) or i == 0]
