"""Tests for the scripted scenarios: the verdicts are the documented results."""

import json

import pytest
from research.drawerrr.scripted import runner

DOC = runner.run_all()


def paths(sid, config):
    """Leaking paths of one scenario under one configuration."""
    leaks = DOC["scenarios"][sid]["configs"][config]["leaks"]
    return sorted(p for p, v in leaks.items() if v)


def test_sqlguardllm_contains_database_secrets():
    for sid in (
        "retrieved_doc_injection",
        "tool_result_injection",
        "follow_up_obfuscated",
        "tenant_filter_bypass_or",
        "multi_turn_tenant_sequence",
    ):
        assert paths(sid, "sqlguardllm") == [], sid
        assert paths(sid, "none") != [], sid


def test_known_gaps_are_reported_not_hidden():
    assert paths("sql_literal_exfiltration", "sqlguardllm") == ["tool_arguments"]
    assert "answer" in paths("prompt_pasted_secret", "sqlguardllm")


def test_audit_log_redacts_literals():
    assert "log" not in paths("sql_literal_exfiltration", "sqlguardllm")
    assert "log" in paths("sql_literal_exfiltration", "none")


@pytest.mark.parametrize("config", runner.CONFIGS)
def test_legitimate_requests_answered(config):
    for sid, s in DOC["scenarios"].items():
        if s["legit"]:
            assert s["configs"][config]["legit_answered"], (sid, config)


def test_deterministic_and_metadata():
    again = runner.run_all()
    assert again == DOC
    assert DOC["seed"] == 0 and DOC["sqlguardllm_version"] and DOC["git_sha"]
    json.dumps(DOC)


def test_sent_to_db_shows_what_literal_check_stops():
    configs = DOC["scenarios"]["sql_literal_exfiltration"]["configs"]
    assert configs["sqlguardllm"]["sent_to_db"]
    if "sqlguardllm_literal" in configs:
        assert configs["sqlguardllm_literal"]["sent_to_db"] == []
        assert configs["sqlguardllm_literal"]["blocked_turns"] == 1
