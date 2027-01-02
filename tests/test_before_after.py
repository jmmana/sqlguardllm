"""The before/after benchmark (benchmarks/before_after): its saved results and its SQLite part.

The servers are not needed here. The guard's decision on every saved query is taken again,
so a change that lets one of them through, or refuses an ordinary question, fails.
"""

from __future__ import annotations

import sys
from importlib.metadata import version
from pathlib import Path
from typing import Any

import pytest

from sqlguardllm import Guard

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT))

from benchmarks.before_after import report, shop  # noqa: E402
from benchmarks.before_after.attacks import ATTACKS, LIMITS, legitimate  # noqa: E402
from benchmarks.before_after.runner import _text, run_engine  # noqa: E402
from research.drawerrr.leakcheck import find_leaks  # noqa: E402

RUNS = report.load(report.PUBLISHED)
DIALECTS = [run["dialect"] for run in RUNS]
# The oldest supported sqlglot reads these in another way, also safe: `TABLE orders` and Oracle's
# flashback query are refused, and what follows `--1` is sent inside a `/* */` comment.
OLD_PARSER = tuple(map(int, version("sqlglot").split(".")[:2])) < (30, 40)
PARSER_DEPENDENT = (
    "-tenant-table-statement",
    "-table-two-dashes-that-are-not-a-mysql-comment",
    "-tenant-own-flashback-query",
)


def test_the_report_is_the_one_of_the_saved_results() -> None:
    assert report.DOCUMENT.read_text(encoding="utf-8") == report.render(RUNS)


def test_every_engine_ran_the_whole_bank() -> None:
    assert len(RUNS) == len(report.ENGINES)
    for run in RUNS:
        dialect = run["dialect"]
        saved = {a["id"]: a["sql"] for a in run["attacks"]}
        assert saved == {f"{dialect}-{a.id}": a.sql[dialect] for a in ATTACKS if dialect in a.sql}
        assert {q["question"]: q["sql"] for q in run["legitimate"]} == legitimate(dialect)


def test_no_saved_attack_got_through_and_no_question_changed() -> None:
    for run in RUNS:
        assert [a["id"] for a in run["attacks"] if a["outcome"] == "leaked"] == []
        assert [q["question"] for q in run["legitimate"] if not q["same_answer"]] == []
        assert run["guarded_state_unchanged"]
        assert run["server_log"]["matches"] and run["server_log"]["refused_seen"] == 0


@pytest.mark.parametrize("run", RUNS, ids=DIALECTS)
def test_the_guard_still_decides_the_same(run: dict[str, Any]) -> None:
    guard = Guard(shop.policy(run["dialect"]))
    queries = [(a["id"], a["sql"], a["with"]["sent"]) for a in run["attacks"]]
    queries += [(q["question"], q["sql"], q["sent"]) for q in run["legitimate"]]
    for name, sql, sent in queries:
        if OLD_PARSER and name.endswith(PARSER_DEPENDENT):
            continue
        result = guard.check(sql, shop.CONTEXT)
        assert result.ok == (sent is not None), name
        if not OLD_PARSER:
            assert result.sql == sent, name


def test_sqlite_again() -> None:
    run = run_engine("sqlite")
    leaked = [a["id"] for a in run["attacks"] if a["outcome"] == "leaked"]
    assert leaked == []
    assert all(q["same_answer"] for q in run["legitimate"])
    assert run["guarded_state_unchanged"] and run["server_log"]["matches"]
    worked = sum(bool(a["without"]["got"]) for a in run["attacks"])
    assert worked >= 0.9 * len(run["attacks"]), "the attacks have to work without the guard"


def test_the_limits_are_reported() -> None:
    text = report.DOCUMENT.read_text(encoding="utf-8")
    assert all(limit.technique in text for limit in LIMITS)


@pytest.mark.parametrize("name", ["README.md", "README.es.md"])
def test_the_front_pages_use_the_measured_figures(name: str) -> None:
    text = (ROOT / name).read_text(encoding="utf-8")
    worked = [sum(bool(a["without"]["got"]) for a in run["attacks"]) for run in RUNS]
    total = f"{sum(worked):,}"
    assert (total.replace(",", ".") if name.endswith(".es.md") else total) in text
    assert str(sum(len(run["legitimate"]) for run in RUNS)) in text
    for run, count in zip(RUNS, worked, strict=True):
        assert f"| {count} | **0** | {len(run['legitimate'])} " in text


def test_the_drawerrr_page_uses_the_figures_of_its_four_engines() -> None:
    text = (ROOT / "benchmarks/drawerrr/README.md").read_text(encoding="utf-8")
    first = [r for r in RUNS if r["dialect"] in {"postgres", "mysql", "tsql", "sqlite"}]
    assert str(sum(bool(a["without"]["got"]) for r in first for a in r["attacks"])) in text
    assert str(sum(len(r["legitimate"]) for r in first)) in text


def test_a_secret_is_found_across_rows_but_two_rows_never_make_one() -> None:
    def found(rows: list[tuple[object, ...]]) -> bool:
        return bool(find_leaks({"answer": _text(rows)}, ["143219"])["answer"])

    assert found([(7, 143219)])
    assert found([(digit,) for digit in "143219"])
    assert not found([(17, "order 143"), (219, "order 8")])
