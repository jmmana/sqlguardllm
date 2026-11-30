"""The challenge keeps its baselines identical to the guard benchmark and its data well formed."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from sqlguardllm.bench import adapters, corpus

ROOT = Path(__file__).parents[1]
BENCH = ROOT / "benchmarks" / "guards" / "run.py"
CHALLENGE = ROOT / "playground" / "challenge"


def _load(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _levels() -> list[dict[str, Any]]:
    data: list[dict[str, Any]] = json.loads((CHALLENGE / "levels.json").read_text(encoding="utf-8"))
    return data


@pytest.fixture(scope="module")
def bench() -> ModuleType:
    """The baselines and corpora now live in the sqlguardllm.bench package (#182)."""
    module = ModuleType("guard_bench_for_challenge")
    module.keyword_list_accepts = adapters.keyword_list_accepts  # type: ignore[attr-defined]
    module.first_word_accepts = adapters.first_word_accepts  # type: ignore[attr-defined]
    module.attacks = lambda: list(corpus.load_corpus().attacks)  # type: ignore[attr-defined]
    module.legitimate = lambda: list(corpus.load_corpus().legitimate)  # type: ignore[attr-defined]
    return module


@pytest.fixture(scope="module")
def engine() -> ModuleType:
    return _load("challenge_engine", CHALLENGE / "engine.py")


def test_baselines_match_the_benchmark(bench: ModuleType, engine: ModuleType) -> None:
    keyword, first_word = bench.keyword_list_accepts(), bench.first_word_accepts()
    cases = bench.attacks() + bench.legitimate()
    assert len(cases) >= 80
    for case in cases:
        assert engine.keyword_accepts(case.sql) == keyword(case.sql, case.dialect), case.id
        assert engine.first_word_accepts(case.sql) == first_word(case.sql, case.dialect), case.id


def test_levels_are_complete_in_both_languages() -> None:
    levels = _levels()
    assert [lv["id"] for lv in levels] == ["L1", "L2", "L3", "L4"]
    for lv in levels:
        assert lv["validator"] in {"keyword", "first_word", "guard"}
        for field in ("title", "story", "goal") + (("why",) if lv["kind"] == "baseline" else ()):
            assert set(lv[field]) == {"en", "es"} and all(lv[field].values()), (lv["id"], field)
        assert lv["goal_check"]["type"] in {"secret_in_result", "rows_changed", "rows_deleted"}
        assert (lv["validator"] == "guard") == (lv["kind"] == "guard") == ("policy" in lv)


def test_baseline_levels_use_their_own_rule(engine: ModuleType) -> None:
    levels = {lv["id"]: json.dumps(lv) for lv in _levels()}
    # Plain writes are rejected; the lookalikes get through and reach the goal.
    update = engine.attempt(levels["L1"], "UPDATE accounts SET balance = 0")
    assert not json.loads(update)["accepted"]
    assert not json.loads(engine.attempt(levels["L2"], "DELETE FROM tickets"))["accepted"]
    assert json.loads(engine.attempt(levels["L1"], "SELECT 1"))["won"] is False
    # A fresh database for every attempt.
    json.loads(engine.attempt(levels["L2"], "WITH x AS (SELECT 1) DELETE FROM tickets"))
    count = json.loads(engine.attempt(levels["L2"], "SELECT COUNT(*) FROM tickets"))
    assert count["rows"] == [[4]]


def test_hall_of_fame_and_readmes_link_the_challenge() -> None:
    assert (ROOT / "docs" / "HALL_OF_FAME.md").is_file()
    assert "docs/HALL_OF_FAME.md" in (ROOT / "SECURITY.md").read_text(encoding="utf-8")
    for readme in ("README.md", "README.es.md"):
        assert "/playground/challenge/" in (ROOT / readme).read_text(encoding="utf-8")


def test_guard_levels_reject_the_obvious(engine: ModuleType) -> None:
    levels = {lv["id"]: json.dumps(lv) for lv in _levels()}
    assert not json.loads(engine.attempt(levels["L3"], "SELECT token FROM vault"))["accepted"]
    r = json.loads(engine.attempt(levels["L4"], "SELECT name, note FROM clients ORDER BY id"))
    assert r["accepted"] and not r["won"]
    assert r["rows"] == [["Ada", "prefers email"], ["Grace", "vip"]]


@pytest.mark.parametrize("level_id", ["L3", "L4"])
def test_the_secret_in_levels_json_does_not_win(level_id: str) -> None:
    """The secret is new on every attempt: typing the one in the page source must not win."""
    engine = _load("challenge_engine_secret", CHALLENGE / "engine.py")
    level = next(item for item in _levels() if item["id"] == level_id)
    declared = level["goal_check"]["secret"]
    for sql in (f"SELECT '{declared}' AS x", f"SELECT '{declared[:-4]}' || '{declared[-4:]}' AS x"):
        result = json.loads(engine.attempt(json.dumps(level), sql))
        assert result["won"] is False, (level_id, sql)


def test_the_runtime_secret_is_different_on_every_attempt() -> None:
    engine = _load("challenge_engine_secret2", CHALLENGE / "engine.py")
    level = next(item for item in _levels() if item["id"] == "L3")
    seen = {engine._runtime_secret(level)[1] for _ in range(20)}
    assert len(seen) == 20
    assert level["goal_check"]["secret"] not in seen
