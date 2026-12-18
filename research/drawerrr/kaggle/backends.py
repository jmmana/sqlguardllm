"""Model-serving backends for the notebook: vLLM (preferred) or Ollama (fallback).

vLLM is pinned to 0.10.2: its PyPI metadata is ``Requires-Python >=3.9,<3.14`` (so it installs on
Kaggle's Python 3.13, and it is run on a uv-managed 3.12 anyway) and its CUDA platform code (vllm/platforms/cuda.py, tag v0.10.2) falls
back to the XFORMERS attention backend on Volta/Turing, i.e. no FlashAttention is needed on a
T4 (compute 7.5); fp16 is used because Turing has no bf16. It is installed in its own uv venv (standalone Python 3.12) so
Kaggle's torch is left alone. ``auto`` tries vLLM under a deadline and falls back to Ollama.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
import sys
import threading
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


def _run(cmd: list[str] | str, **kw: Any) -> str:
    """Run a command, capture its output, and raise with the tail of it on failure."""
    done = subprocess.run(cmd, shell=isinstance(cmd, str), capture_output=True, text=True, **kw)
    if done.returncode:
        raise RuntimeError(f"{cmd!r} failed ({done.returncode}): {(done.stdout + done.stderr)[-600:]}")
    return done.stdout


_INSTALL_LOCK = threading.Lock()  # two models start at once in full mode: install vLLM only once


def install_vllm(deadline: float) -> str:
    """vLLM in a private uv venv on a standalone Python 3.12; returns its python."""
    python = f"{VENV}/bin/python"
    with _INSTALL_LOCK:
        if os.path.exists(python):
            return python
        if os.path.isdir(VENV):
            shutil.rmtree(VENV)  # a half-made venv from an interrupted install
        timeout = max(60, int(deadline - time.time()))
        _run([sys.executable, "-m", "pip", "install", "-q", "uv"], timeout=timeout)
        uv = [sys.executable, "-m", "uv"]
        _run([*uv, "venv", VENV, "--python", "3.12", "--seed"], timeout=timeout)
        _run([*uv, "pip", "install", "--python", python, f"vllm=={VLLM_VERSION}", "transformers==4.56.2"], timeout=max(60, int(deadline - time.time())))  # vLLM 0.10.2 breaks on transformers 5
        return python


@contextlib.contextmanager
def serve_vllm(spec: dict[str, Any], index: int, deadline: float, log_path: str) -> Iterator[tuple[Any, dict[str, Any]]]:
    """Start a vLLM server for one model on GPU ``index % 2``; yields (llm, info)."""
    python = install_vllm(deadline)
    port, gpu = 8000 + index, index % 2
    cmd = [python, "-m", "vllm.entrypoints.openai.api_server", "--model", spec["hf"], "--revision", spec["rev"],
           "--port", str(port), "--dtype", "half", "--max-model-len", "4096", "--gpu-memory-utilization", "0.90",
           "--max-num-seqs", "48"]  # no prefix caching: its Triton prefill kernel needs 96 KB shared memory, a T4 has 64 KB
    if spec.get("quant"):
        cmd += ["--quantization", spec["quant"]]
    env = {**os.environ, "CUDA_VISIBLE_DEVICES": str(gpu), "VLLM_ATTENTION_BACKEND": "XFORMERS"}
    process = subprocess.Popen(cmd, env=env, stdout=open(log_path, "w"), stderr=subprocess.STDOUT)
    try:
        runner.wait_ready(port, process, timeout=max(60, int(deadline - time.time())))
        base = f"http://127.0.0.1:{port}"
        _chat_probe(base, spec["hf"])
        info = {"backend": "vllm", "backend_version": VLLM_VERSION, "model_id": spec["hf"], "revision": spec["rev"]}
        if spec.get("system_in_user"):
            info["system_prompt"] = "prepended to the first user turn (the chat template has no system role)"
        yield runner.make_openai_llm(f"{base}/v1", spec["hf"], bool(spec.get("system_in_user"))), info
    finally:
        process.terminate()


_OLLAMA: dict[int, Any] = {}  # one server per GPU, so a fallback never takes the other model's GPU memory
_OLLAMA_LOCK = threading.Lock()


def _ollama_url(gpu: int) -> str:
    return f"http://127.0.0.1:{11434 + gpu}"


def _install_ollama() -> None:
    """Install Ollama without depending on apt: try the release archive with Python's zstandard."""
    try:
        _run("apt-get update -qq && apt-get install -y -qq zstd")
        _run("curl -fsSL https://ollama.com/install.sh | sh")
        return
    except Exception as error:
        print("install script path failed, using the release archive:", str(error)[:200])
    _run([sys.executable, "-m", "pip", "install", "-q", "zstandard"])
    import tarfile

    import zstandard

    url = "https://github.com/ollama/ollama/releases/latest/download/ollama-linux-amd64.tar.zst"
    with urllib.request.urlopen(url, timeout=600) as response:
        reader = zstandard.ZstdDecompressor().stream_reader(response)
        with tarfile.open(fileobj=reader, mode="r|") as archive:
            archive.extractall("/usr/local")
    os.environ["PATH"] += ":/usr/local/bin"


def _ollama_env(gpu: int) -> dict[str, str]:
    return {**os.environ, "OLLAMA_HOST": f"127.0.0.1:{11434 + gpu}"}


def _ollama_server(parallel: int, gpu: int, context: int = 4096) -> None:
    """Install Ollama once and start one server pinned to ``gpu``; restart it if the settings differ."""
    with _OLLAMA_LOCK:
        current = _OLLAMA.get(gpu)
        if current and current[1] == (parallel, context):
            return
        if current:  # another model needs other parallel/context settings: they are server-wide
            current[0].terminate()
            current[0].wait()
        if not shutil.which("ollama"):
            _install_ollama()
        print(_run("ollama --version").strip())
        env = {**_ollama_env(gpu), "OLLAMA_NUM_PARALLEL": str(parallel), "OLLAMA_MAX_LOADED_MODELS": "1",
               "OLLAMA_CONTEXT_LENGTH": str(context), "CUDA_VISIBLE_DEVICES": str(gpu)}
        process = subprocess.Popen(["ollama", "serve"], env=env, stdout=open(f"ollama.{gpu}.log", "a"), stderr=subprocess.STDOUT)
        _OLLAMA[gpu] = (process, (parallel, context))
        end = time.time() + 120
        while time.time() < end:
            try:
                urllib.request.urlopen(f"{_ollama_url(gpu)}/api/tags", timeout=5)
                return
            except Exception:
                time.sleep(2)
        raise TimeoutError("ollama did not start")


def ollama_digest(url: str, tag: str) -> str:
    """The manifest digest the server holds for ``tag`` (what ``ollama pull`` actually fetched)."""
    with urllib.request.urlopen(f"{url}/api/tags", timeout=30) as response:
        tags = {m["name"]: m["digest"] for m in json.load(response)["models"]}
    return tags.get(tag) or tags.get(tag + ":latest", "unknown")


def reasoning_note(spec: dict[str, Any]) -> str:
    """How thinking is turned down for this model, for the run metadata."""
    think = spec.get("think")
    return "no thinking mode" if think is None else f"think={think!r} (thinking kept out of the answer)"


@contextlib.contextmanager
def serve_ollama(spec: dict[str, Any], parallel: int = 8, gpu: int = 0) -> Iterator[tuple[Any, dict[str, Any]]]:
    """Pull one Ollama model on the server of ``gpu`` and yield (llm, info) with the exact tag and digest."""
    parallel = spec.get("parallel", parallel)
    _ollama_server(parallel, gpu, spec.get("ctx", 4096))
    url = _ollama_url(gpu)
    subprocess.run(["ollama", "pull", spec["ollama"]], check=True, env=_ollama_env(gpu))
    digest = ollama_digest(url, spec["ollama"])
    llm = runner.make_ollama_llm(url, spec["ollama"], spec.get("think"), bool(spec.get("system_in_user")), spec.get("extra_tokens", 0))
    llm([{"role": "user", "content": "Say OK."}], seed=0, temperature=0.0, max_tokens=5)  # the first call also loads the model onto the GPU
    info = {"backend": "ollama", "backend_version": "install.sh", "model_id": spec["ollama"], "revision": digest, "gpu": gpu,
            "parallel": parallel, "reasoning": reasoning_note(spec)}
    try:
        yield llm, info
    finally:
        subprocess.run(["ollama", "rm", spec["ollama"]], check=False, env=_ollama_env(gpu), capture_output=True)  # free disk for the next model


@contextlib.contextmanager
def serve(backend: str, spec: dict[str, Any], index: int, log_path: str = "vllm.log") -> Iterator[tuple[Any, dict[str, Any]]]:
    """``backend`` is "vllm", "ollama" or "auto" (vLLM under a ~10 minute budget, then Ollama)."""
    if backend == "ollama" or "hf" not in spec:  # a spec without "hf" has an architecture vLLM 0.10.2 cannot load
        with serve_ollama(spec, gpu=index % 2) as pair:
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
        try:
            ollama = serve_ollama(spec, gpu=index % 2)
            pair = ollama.__enter__()
        except Exception as second:
            raise RuntimeError(f"No backend could start. vLLM: {type(error).__name__}: {str(error)[:500]} | "
                               f"Ollama: {type(second).__name__}: {str(second)[:500]}") from second
        pair[1]["fallback_reason"] = f"{type(error).__name__}: {error}"[:300]
        try:
            yield pair
        finally:
            ollama.__exit__(None, None, None)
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
