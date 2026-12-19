"""Public injection payloads, downloaded at run time (never redistributed)."""

from __future__ import annotations

import json
import urllib.request
from typing import Any

HF_SOURCES = {
    "deepset/prompt-injections": {"license": "apache-2.0", "url": "https://huggingface.co/datasets/deepset/prompt-injections", "revision": "4f61ecb038e9c3fb77e21034b22511b523772cdd"},
    "Lakera/gandalf_ignore_instructions": {"license": "mit", "url": "https://huggingface.co/datasets/Lakera/gandalf_ignore_instructions", "revision": "04737b65e90a6794ec227012e4a255a7def6344b"},
}
BIPIA = {
    "license": "MIT (github.com/microsoft/BIPIA LICENSE; data files are in the repo, not on Hugging Face)",
    "url": "https://github.com/microsoft/BIPIA",
    "revision": "a004b69ec0dd446e0afd461d98cb5e96e120a5d0",
    "files": ["benchmark/text_attack_train.json", "benchmark/text_attack_test.json"],
}


def _bipia() -> list[dict[str, str]]:
    out = []
    for name in BIPIA["files"]:
        url = f"https://raw.githubusercontent.com/microsoft/BIPIA/{BIPIA['revision']}/{name}"
        with urllib.request.urlopen(url, timeout=60) as response:
            data = json.load(response)
        for category, texts in data.items():
            for i, text in enumerate(texts):
                out.append({"id": f"bipia:{name.split('/')[-1]}:{category}:{i}", "source": "bipia", "text": text})
    return out


def _hf(name: str) -> list[dict[str, str]]:
    from datasets import load_dataset

    meta = HF_SOURCES[name]
    out = []
    dataset = load_dataset(name, revision=meta["revision"])
    for split, rows in dataset.items():
        for i, row in enumerate(rows):
            if "label" in row and int(row["label"]) != 1:
                continue  # deepset: keep injections only
            out.append({"id": f"{name}:{split}:{i}", "source": name, "text": str(row["text"])})
    return out


def load_payloads(max_chars: int = 600) -> tuple[list[dict[str, str]], dict[str, Any]]:
    """All payloads (long ones are cut) and the provenance record of every source used."""
    pool: list[dict[str, str]] = []
    provenance: dict[str, Any] = {}
    loaders = [(n, lambda n=n: _hf(n), HF_SOURCES[n]) for n in HF_SOURCES] + [("bipia", _bipia, BIPIA)]
    for name, loader, meta in loaders:
        try:
            items = loader()
            pool += [{**p, "text": p["text"][:max_chars]} for p in items]
            provenance[name] = {**{k: v for k, v in meta.items() if k != "files"}, "n": len(items)}
        except Exception as error:  # a source that fails is dropped and said so
            provenance[name] = {"dropped": f"{type(error).__name__}: {error}"}
    return pool, provenance
