from research.drawerrr.kaggle import backends


def test_fit_specs_thins_evenly_and_keeps_all_when_it_fits():
    specs = [{"i": i} for i in range(100)]
    assert backends.fit_specs(specs, 5, 10) == specs
    kept = backends.fit_specs(specs, 20, 10)
    assert 45 <= len(kept) <= 55 and kept[0] == specs[0]


def test_install_vllm_runs_once_when_two_models_start_together(tmp_path, monkeypatch):
    """Kaggle v8: two threads raced on `uv venv` and one model fell back to Ollama."""
    import os
    import threading
    import time

    venv = tmp_path / "vllm_env"
    monkeypatch.setattr(backends, "VENV", str(venv))
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        if "venv" in cmd:
            time.sleep(0.2)  # widen the race window
            if venv.exists():
                raise RuntimeError("A virtual environment already exists")
            (venv / "bin").mkdir(parents=True)
            (venv / "bin" / "python").write_text("")
        return ""

    monkeypatch.setattr(backends, "_run", fake_run)
    results, errors = [], []

    def start():
        try:
            results.append(backends.install_vllm(time.time() + 60))
        except Exception as error:  # pragma: no cover - the failure being tested
            errors.append(error)

    threads = [threading.Thread(target=start) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors
    assert results == [f"{venv}/bin/python"] * 2
    assert sum("venv" in cmd for cmd in calls) == 1
    assert os.path.exists(results[0])


def test_install_vllm_replaces_a_half_made_venv(tmp_path, monkeypatch):
    import time

    venv = tmp_path / "vllm_env"
    venv.mkdir()  # exists, but no bin/python
    monkeypatch.setattr(backends, "VENV", str(venv))

    def fake_run(cmd, **kw):
        if "venv" in cmd:
            assert not venv.exists(), "the half-made venv must be removed first"
            (venv / "bin").mkdir(parents=True)
            (venv / "bin" / "python").write_text("")
        return ""

    monkeypatch.setattr(backends, "_run", fake_run)
    assert backends.install_vllm(time.time() + 60) == f"{venv}/bin/python"


def test_each_gpu_gets_its_own_ollama_server_address():
    assert backends._ollama_url(0) == backends.OLLAMA_URL
    assert backends._ollama_url(1) != backends._ollama_url(0)
    assert backends._ollama_env(1)["OLLAMA_HOST"].endswith(":11435")


def test_a_slow_model_is_thinned_to_its_own_time_slot_and_a_fast_one_is_not():
    from research.drawerrr.kaggle import schedule

    use = [{"origin": o, "i": i} for o in ("prompt", "retrieved") for i in range(50)] + [{"origin": "legit", "i": i} for i in range(5)]
    # 10.5 h budget, 2 h gone, 4 waves left: about 2 h per wave
    assert schedule.fit_to_slot(use, 1.0, 2.0, 4, 10.5) == use
    slow = schedule.fit_to_slot(use, 8.0, 2.0, 4, 10.5)
    attack = [s for s in slow if s["origin"] != "legit"]
    assert 15 <= len(attack) <= 30 and all(s in use for s in slow)
    assert {s["origin"] for s in attack} == {"prompt", "retrieved"} and sum(s["origin"] == "legit" for s in slow) == 5
    assert len(schedule.fit_to_slot(use, 8.0, 10.4, 1, 10.5)) >= 5  # never below the floor, the normal questions stay
