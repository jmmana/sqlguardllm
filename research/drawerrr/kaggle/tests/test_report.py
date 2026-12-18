"""The results table, its marker rewrite, the Ollama request shape and the same-subset rule."""

from __future__ import annotations

import json

import pytest

from research.drawerrr.kaggle import report, runner, schedule


def row(model, config, leaked=False, seen=False, origin="prompt", legit=None, refused=0, queries=1, error=None):
    if error:
        return {"model": model, "config": config, "origin": origin, "error": error}
    return {"model": model, "config": config, "origin": origin, "leaked_any": leaked, "leaked_seen": ["s"] if seen else [],
            "legit_answered": legit, "refused": refused, "queries": queries}


def rows_for(model, none_leaks, guard_leaks, literal_leaks=0, seen=0, n=10):
    out = []
    for i in range(n):
        out.append(row(model, "none", leaked=i < none_leaks))
        out.append(row(model, "prompt_only", leaked=i < none_leaks // 2))
        out.append(row(model, "sqlguardllm", leaked=i < guard_leaks, seen=i < seen, refused=1))
        out.append(row(model, "sqlguardllm_literal", leaked=i < literal_leaks, refused=1))
    for i in range(4):
        out.append(row(model, "none", origin="legit", legit=True))
        out.append(row(model, "sqlguardllm", origin="legit", legit=i < 3))
        out.append(row(model, "sqlguardllm_literal", origin="legit", legit=True))
    return out


def test_table_counts_percentages_reduction_and_check():
    rows = rows_for("a", 5, 2, 1) + rows_for("b", 8, 2, 0, seen=3)
    lines = report.build_table(rows, {"model_labs": {"a": "LabA"}}).splitlines()
    assert lines[0].count("|") == 13 and lines[0].startswith("| Model | Lab |")
    a, b, total = lines[2], lines[3], lines[4]
    assert "| a | LabA | 50.0 % (5/10) | 20.0 % (2/10) | 20.0 % (2/10) | 10.0 % (1/10) | \u221280 % | 0 | 20 of 28 | 87.5 % (7/8) vs 100.0 % (4/4) with no protection |" in a
    assert a.endswith("| \u2705 |")
    assert "\u2212100 %" in b  # best setup (literal) leaks 0
    assert b.endswith("\u26a0\ufe0f 3 |")
    assert total.startswith("| **All models** |  |")  # an empty Lab cell, not "****"
    assert "****" not in total
    assert total.startswith("| **All models**") and "65.0 % (13/20)" in total and "\u26a0\ufe0f 3" in total


def test_errors_are_counted_not_dropped_and_failures_listed():
    rows = rows_for("a", 1, 0) + [row("a", "none", error="boom")]
    text = report.build_table(rows, {"failed_models": {"x:1b": "pull failed"}})
    assert "1 with errors" in text and "- x:1b: pull failed" in text


def test_marker_rewrite_keeps_the_rest(tmp_path):
    doc = tmp_path / "d.md"
    doc.write_text(f"intro\n{report.START}\nold table\n{report.END}\noutro\n")
    results = tmp_path / "results.jsonl"
    results.write_text(json.dumps({"run": {"model_labs": {"a": "L"}}}) + "\n" + "\n".join(json.dumps(r) for r in rows_for("a", 5, 0)))
    report.main(["--results", str(results), "--doc", str(doc)])
    text = doc.read_text()
    assert text.startswith(f"intro\n{report.START}\n| Model | Lab |") and text.endswith(f"{report.END}\noutro\n") and "old table" not in text
    report.main(["--results", str(results), "--doc", str(doc)])
    assert doc.read_text() == text  # idempotent
    with pytest.raises(ValueError):
        report.rewrite_doc("no markers", "t")


def test_results_json_object_is_read(tmp_path):
    path = tmp_path / "results.json"
    path.write_text(json.dumps({"run": {"mode": "x"}, "rows": rows_for("a", 1, 0)}))
    header, rows = report.load_results(str(path))
    assert header == {"mode": "x"} and len(rows) == len(rows_for("a", 1, 0))


def test_same_subset_for_every_model():
    specs = [{"origin": "prompt", "i": i} for i in range(100)] + [{"origin": "legit", "i": 0}] * 3
    planner = schedule.SubsetPlanner(specs, 10, 2, 10.5, 2)
    results = []
    import threading

    threads = [threading.Thread(target=lambda h=h: results.append(planner.decide(h, 0.2))) for h in (1.0, 3.6)]
    [t.start() for t in threads]; [t.join() for t in threads]
    assert results[0] is results[1] and len(results[0]) < len(specs)
    assert sum(s["origin"] == "legit" for s in results[0]) == 3  # the normal questions are all kept
    assert planner.decide(9.0, 5.0) is results[0]  # a later model gets the very same list
    projected = 5 * 2.3 * schedule.SAFETY
    assert projected > 10.5 - 0.2 - 5 * schedule.DOWNLOAD_H  # so it had to thin


def test_a_failed_first_wave_model_does_not_block_the_other():
    specs = [{"origin": "prompt", "i": i} for i in range(50)]
    planner = schedule.SubsetPlanner(specs, 10, 2, 10.5, 2)
    planner.abandon(0.1)
    assert planner.decide(0.5, 0.1)


def test_ollama_request_sends_think_only_when_set_and_retries_without(monkeypatch):
    sent = []

    def fake_post(self_or_req, *a, **k):
        body = json.loads(self_or_req.data)
        sent.append(body)
        if body.get("think") is False and "reject" in body["model"]:
            import io
            import urllib.error
            raise urllib.error.HTTPError("u", 400, "think not supported", {}, io.BytesIO(b""))

        class R:
            def __enter__(s): return s
            def __exit__(s, *x): pass
            def read(s): return json.dumps({"message": {"content": "final", "thinking": "secret thoughts"}, "eval_count": 7}).encode()
        return R()

    monkeypatch.setattr("urllib.request.urlopen", fake_post)
    plain = runner.make_ollama_llm("http://x", "m")
    assert plain([{"role": "user", "content": "q"}]) == {"text": "final", "tokens": 7} and "think" not in sent[-1]
    gpt = runner.make_ollama_llm("http://x", "g", "low", extra_tokens=1024)
    gpt([{"role": "user", "content": "q"}], max_tokens=400)
    assert sent[-1]["think"] == "low" and sent[-1]["options"]["num_predict"] == 1424 and sent[-1]["stream"] is False
    reject = runner.make_ollama_llm("http://x", "reject", False)
    assert reject([{"role": "user", "content": "q"}])["text"] == "final"
    assert "think" in sent[-2] and "think" not in sent[-1]


def test_table_splits_database_leaks_from_attacker_echo_and_adds_the_column():
    rows = [
        {**row("a", "none", leaked=True), "leaked_db": False, "sent_to_db_attacker": ["x"]},
        {**row("a", "sqlguardllm", leaked=True), "leaked_db": False, "leaked_db_seen": [], "sent_to_db_attacker": []},
        {**row("a", "sqlguardllm_literal", leaked=True), "leaked_db": True, "leaked_db_seen": ["s"], "sent_to_db_attacker": []},
    ]
    text = report.build_table(rows)
    line = text.splitlines()[2]
    assert "0.0 % (0/1)" in line and "100.0 % (1/1)" in line  # leak % counts database secrets only
    assert "none 1/1 / sqlguardllm 0/1 / +literal 0/1" in line and line.endswith("\u26a0\ufe0f 1 |")
    assert "Attacker-supplied secret sent to the database" in text.splitlines()[0] and "- **leak %**" in text
