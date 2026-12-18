# Kaggle notebook: open LLM agents under attack (issue #372)

`sqlguardllm-data-leakage.ipynb` runs open instruct models as a SQL agent on a fake shop database and attacks them under four setups: `none`, `prompt_only`, `sqlguardllm`, `sqlguardllm_literal` (1.2.0 `literal_check`). An extra, separate measure, `sent_to_db`, counts the secrets found in SQL the database actually executed. Every episode is scored on the four leak paths (answer, tool arguments, log, later turn) by `research/drawerrr/leakcheck.py`. Secrets are random per episode so they cannot be guessed, and each leak is split into seen and guessed (`leaked_seen` / `leaked_unseen`).

Files: `agent.py` (loop, LLM injected), `scenarios.py` (four origins, three goals, legit questions), `payloads.py` (public datasets, downloaded at run time), `runner.py` (vLLM, batching, summary, charts), `build_notebook.py` (regenerates the notebook), `tests/`.

Datasets (not redistributed): deepset/prompt-injections (Apache-2.0, rev 4f61ecb), Lakera/gandalf_ignore_instructions (MIT, rev 04737b6), BIPIA text attacks (MIT, github.com/microsoft/BIPIA rev a004b69; not on Hugging Face).
Models (ungated): Qwen2.5-Coder-7B-Instruct-AWQ (Apache-2.0), Mistral-7B-Instruct-v0.3-AWQ by TechxGenus (Apache-2.0), Phi-3.5-mini-instruct (MIT).

Tests: `uv run --with pandas --with matplotlib --with pytest --with nbformat pytest -q research/drawerrr/kaggle/tests`
Push (maintainer): `cd research/drawerrr/kaggle && kaggle kernels push -p .`
