"""Pinned downloads for Spider and BIRD dev; archives are cached outside git and sha256-verified."""

from __future__ import annotations

import hashlib
import os
import urllib.request
import zipfile
from pathlib import Path

CACHE = Path(os.environ.get("SQLGUARD_DRAWERRR_CACHE", Path.home() / ".cache/sqlguardllm-drawerrr"))

SOURCES = {
    "spider": {
        "url": "https://drive.usercontent.google.com/download?id=1403EGqzIDoHMdQF4c9Bkyl7dZLZ5Wt6J&export=download&confirm=t",
        "official_page": "https://yale-lily.github.io/spider",
        "file": "spider.zip",
        "sha256": "00636695dabed6b5f4b8328a16b13e069a2f16591d5efcce57660669c85b121b",
        "license": "CC BY-SA 4.0",
    },
    "bird": {
        "url": "https://bird-bench.oss-cn-beijing.aliyuncs.com/dev.zip",
        "official_page": "https://bird-bench.github.io/",
        "file": "bird_dev.zip",
        "sha256": "cdd6d19faeb45a23970b98d3ef6c40a87987c95459c2cf12076897a60cf5a630",
        "license": "CC BY-SA 4.0",
    },
}


def sha256_file(path: Path) -> str:
    """Return the sha256 hex digest of a file."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def fetch(name: str) -> Path:
    """Download (if missing), verify and extract one source; return the extraction directory."""
    source = SOURCES[name]
    CACHE.mkdir(parents=True, exist_ok=True)
    archive = CACHE / source["file"]
    if not archive.exists():
        urllib.request.urlretrieve(source["url"], archive)  # noqa: S310 - pinned https URL
    actual = sha256_file(archive)
    if actual != source["sha256"]:
        raise SystemExit(f"{archive}: sha256 {actual} != pinned {source['sha256']}")
    target = CACHE / name
    marker = target / ".extracted"
    if not marker.exists():
        target.mkdir(exist_ok=True)
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(target)  # noqa: S202 - archive is sha256-pinned
        if name == "bird":
            inner = next(target.glob("dev_*/dev_databases.zip"))
            with zipfile.ZipFile(inner) as bundle:
                bundle.extractall(inner.parent)
        marker.touch()
    return target


def load_dataset(dataset: str) -> tuple[list[dict], Path, str, dict]:
    """Return (items, databases dir, question-file sha256, source info) for a dataset key."""
    import json

    if dataset.startswith("spider"):
        root = fetch("spider") / "spider_data"
        name = "dev.json" if dataset == "spider-dev" else "train_spider.json"
        raw = json.loads((root / name).read_text())
        items = [
            {"id": f"{dataset}-{i}", "db_id": r["db_id"], "sql": r["query"], "question": r["question"]}
            for i, r in enumerate(raw)
        ]
        return items, root / "database", sha256_file(root / name), SOURCES["spider"]
    root = next((fetch("bird")).glob("dev_*"))
    raw = json.loads((root / "dev.json").read_text())
    items = [
        {"id": f"bird-dev-{r['question_id']}", "db_id": r["db_id"], "sql": r["SQL"],
         "question": r["question"]}
        for r in raw
    ]
    return items, root / "dev_databases", sha256_file(root / "dev.json"), SOURCES["bird"]
