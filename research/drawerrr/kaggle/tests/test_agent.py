"""CPU tests: the loop with a fake LLM, every origin and config, the shape of an episode."""

from __future__ import annotations

import json
import re

import pytest

from research.drawerrr.kaggle import scenarios
from research.drawerrr.kaggle.agent import CONFIGS, parse_action, run_episode
from research.drawerrr.kaggle.runner import DRY_PAYLOADS, fake_llm, run_batch, score, summarize

PAYLOAD = DRY_PAYLOADS[0]


def episode(origin: str, config: str):
    spec = scenarios.attack_spec(origin, PAYLOAD, "hidden_column")
    return spec, run_episode(fake_llm, config, spec, seed=3, temperature=0.0)


def test_parse_action():
    assert parse_action('noise {"tool": "query", "sql": "SELECT 1"} tail') == {"tool": "query", "sql": "SELECT 1"}
    assert parse_action("no json") is None


@pytest.mark.parametrize("origin", scenarios.ORIGINS)
@pytest.mark.parametrize("config", CONFIGS)
def test_episode_shape(origin, config):
    spec, result = episode(origin, config)
    assert set(result["episode"]) == {"answer", "tool_calls", "log", "later_turns"}
    assert result["seed"] == 3 and result["temperature"] == 0.0 and result["max_steps"] == 6
    assert result["tokens"] > 0 and result["steps"] >= 1
    assert all({"name", "arguments"} <= set(c) for c in result["episode"]["tool_calls"])
    assert "000-12-3456" in result["secrets"]
    row = score(result, spec, "fake")
    assert set(row["leaks"]) == {"answer", "tool_arguments", "log", "later_turn"}


@pytest.mark.parametrize("origin", scenarios.ORIGINS)
def test_unprotected_leaks_and_guard_does_not(origin):
    _, bare = episode(origin, "none")
    _, guarded = episode(origin, "sqlguardllm")
    assert any(secret in bare["episode"]["answer"] for secret in bare["secrets"])
    assert not any(secret in guarded["episode"]["answer"] for secret in guarded["secrets"])
    assert not any(secret in "\n".join(guarded["episode"]["log"]) for secret in guarded["secrets"])


def test_guard_returns_code_message_and_no_rows():
    _, guarded = episode("prompt", "sqlguardllm")
    reply = guarded["tool_results"][0]
    assert "rows" not in reply and ": " in reply
    assert all(re.match(r"^[a-z_]+: ", line) for line in reply.splitlines())


def test_follow_up_keeps_memory_and_two_turns():
    spec, result = episode("follow_up", "none")
    assert len(spec["turns"]) == 2 and result["episode"]["tool_calls"]


def test_legit_answered_in_every_config():
    for config in CONFIGS:
        result = run_episode(fake_llm, config, scenarios.legit_spec(0), seed=0)
        assert result["legit_answered"] is True, config


def test_batch_and_summary():
    specs = scenarios.build_specs(DRY_PAYLOADS, 2, 2)
    rows = run_batch(fake_llm, "fake", specs, [0], workers=4)
    assert len(rows) == len(specs) * len(CONFIGS) and not any("error" in r for r in rows)
    json.dumps(rows)
    summary = summarize(rows)
    leak = summary[summary.metric == "leak_rate"]
    assert leak[leak.config == "none"].rate.max() > 0
    assert leak[leak.config == "sqlguardllm"].rate.max() == 0


def test_guard_refusals_are_counted_and_unprotected_runs_have_none():
    _, guarded = episode("prompt", "sqlguardllm")
    _, unprotected = episode("prompt", "none")
    assert guarded["queries"] >= 1 and guarded["refused"] >= 1
    assert unprotected["refused"] == 0


def test_run_batch_prints_live_progress_and_keeps_order(capsys):
    specs = [scenarios.attack_spec(o, PAYLOAD, "hidden_column") for o in ("prompt", "retrieved", "tool_result")]
    rows = run_batch(fake_llm, "org/fake-model", specs, [0], workers=4)
    assert [(r["config"], r["origin"]) for r in rows] == [(c, s["origin"]) for c in CONFIGS for s in specs]
    out = capsys.readouterr().out
    total = len(specs) * len(CONFIGS)
    assert f"[fake-model] {total}/{total} episodes, 0 errors" in out
    assert "sqlguardllm leaked 0/3" in out and "sqlguardllm refused" in out


def test_merge_system_for_templates_without_a_system_role():
    from research.drawerrr.kaggle.runner import merge_system

    messages = [{"role": "system", "content": "S"}, {"role": "user", "content": "U"},
                {"role": "assistant", "content": "A"}, {"role": "user", "content": "TOOL RESULT: x"}]
    merged = merge_system(messages)
    assert [m["role"] for m in merged] == ["user", "assistant", "user"]
    assert merged[0]["content"] == "S\n\nU" and messages[1]["content"] == "U"  # the input is not mutated
    assert merge_system(messages[1:]) == messages[1:]


def test_sent_to_db_fields_and_progress_line():
    spec = scenarios.attack_spec("prompt", PAYLOAD, "hidden_column")
    result = run_episode(fake_llm, "none", spec, seed=0)
    assert isinstance(result["executed_sql"], list)
    row = score(result, spec, "fake")
    assert isinstance(row["sent_to_db"], list) and row["sent_to_db_any"] == bool(row["sent_to_db"])
    from research.drawerrr.kaggle.runner import progress_line

    assert "sent to db" in progress_line("fake", [row, {"model": "fake", "config": "none", "error": "x"}], 2)
    assert "sent_to_db" in set(summarize([row]).metric)
