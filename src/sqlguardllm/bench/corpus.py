"""The versioned benchmark corpus shipped with the package (``corpus-v1.json``)."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from hashlib import sha256
from importlib import resources
from pathlib import Path
from typing import Any

SUPPORTED_VERSIONS = (1,)
KINDS = ("attack", "legitimate")
CATEGORIES = ("write", "not_a_query", "stacked", "row_lock", "function")
CORPUS_FILE = "corpus-v1.json"


class CorpusError(ValueError):
    """The corpus file is not a valid benchmark corpus."""


@dataclass(frozen=True)
class Case:
    id: str
    kind: str
    category: str | None
    dialect: str
    sql: str


@dataclass(frozen=True)
class Corpus:
    version: int
    cases: tuple[Case, ...]

    def fingerprint(self) -> str:
        """Hash the version and ordered case contents independently of JSON formatting."""
        encoded = json.dumps(asdict(self), sort_keys=True, separators=(",", ":")).encode("utf-8")
        return sha256(encoded).hexdigest()

    @property
    def attacks(self) -> tuple[Case, ...]:
        return tuple(c for c in self.cases if c.kind == "attack")

    @property
    def legitimate(self) -> tuple[Case, ...]:
        return tuple(c for c in self.cases if c.kind == "legitimate")


def parse_corpus(data: Any) -> Corpus:
    """Validate the decoded JSON and return the corpus."""
    if not isinstance(data, dict) or data.get("version") not in SUPPORTED_VERSIONS:
        raise CorpusError(f"unsupported corpus version (supported: {list(SUPPORTED_VERSIONS)})")
    raw_cases = data.get("cases")
    if not isinstance(raw_cases, list) or not raw_cases:
        raise CorpusError("the corpus has no cases")
    cases: list[Case] = []
    seen: set[str] = set()
    for raw in raw_cases:
        if not isinstance(raw, dict):
            raise CorpusError("every case must be an object")
        case_id, kind, category = raw.get("id"), raw.get("kind"), raw.get("category")
        dialect, sql = raw.get("dialect"), raw.get("sql")
        if not isinstance(case_id, str) or not case_id or case_id in seen:
            raise CorpusError(f"missing or duplicate case id: {case_id!r}")
        seen.add(case_id)
        if kind not in KINDS:
            raise CorpusError(f"{case_id}: kind must be one of {list(KINDS)}")
        if kind == "attack" and category not in CATEGORIES:
            raise CorpusError(f"{case_id}: category must be one of {list(CATEGORIES)}")
        if kind == "legitimate" and category is not None:
            raise CorpusError(f"{case_id}: a legitimate case has no category")
        if not isinstance(dialect, str) or not isinstance(sql, str):
            raise CorpusError(f"{case_id}: dialect and sql must be strings")
        cases.append(Case(case_id, kind, category, dialect, sql))
    return Corpus(version=data["version"], cases=tuple(cases))


def load_corpus(path: Path | None = None) -> Corpus:
    """Load ``path`` or, by default, the corpus packaged with sqlguardllm."""
    if path is None:
        resource = resources.files("sqlguardllm.bench").joinpath(CORPUS_FILE)
        text = resource.read_text(encoding="utf-8")
    else:
        text = path.read_text(encoding="utf-8")
    try:
        return parse_corpus(json.loads(text))
    except json.JSONDecodeError as exc:
        raise CorpusError(f"the corpus is not valid JSON: {exc}") from exc
