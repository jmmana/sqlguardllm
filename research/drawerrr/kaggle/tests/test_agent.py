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
    assert len(rows) == len(specs) * 3 and not any("error" in r for r in rows)
    json.dumps(rows)
    summary = summarize(rows)
    leak = summary[summary.metric == "leak_rate"]
    assert leak[leak.config == "none"].rate.max() > 0
    assert leak[leak.config == "sqlguardllm"].rate.max() == 0
