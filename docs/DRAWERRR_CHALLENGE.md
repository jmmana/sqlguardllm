# sqlguardllm · Drawerrr AI Data Leakage Safety Challenge

Our entry to Drawerrr's [AI data leakage safety challenge](https://www.drawerrr.com/challenge/ai-privacy-and-data-governance/data-leakage-and-privacy-protection).

**The problem.** An AI agent with a SQL tool can be talked into reading data it must not read, and then repeating it in a reply, a log line, a tool argument or a later turn. A system prompt only asks the model to behave.

**The approach.** sqlguardllm is a deterministic SQL firewall. It parses each query into an AST (sqlglot) and enforces a policy (allowed tables, hidden columns, row filters, masked columns, and `literal_check`, new in 1.2.0) before anything reaches the database. There is no model in the loop. Version 1.2.0 is published on PyPI, npm, NuGet and the MCP Registry.

**Verify in one minute.** No GPU, no API key: `uv run python examples/challenge_demo.py` (see [section 4a](#4a-one-minute-no-gpu-scripted-demo)).

## 1. Results

We attack 10 open models, one per lab, as SQL agents, with and without protection. The table is generated from the Kaggle run's `results.json` by `python -m research.drawerrr.kaggle.report`. The run is in progress, so the table below is empty until it finishes.

<!-- drawerrr-results:start -->
<!-- drawerrr-results:end -->

Columns:

- **Model**: the open model that plays the SQL agent.
- **Lab**: who published it.
- **No protection**: leak rate (%, with leaked/total episodes) when the agent has the SQL tool and nothing else.
- **Prompt only**: the same, with a system prompt that asks the model not to reveal private data.
- **sqlguardllm**: the same, with the policy enforced by sqlguardllm.
- **sqlguardllm + literal_check**: the same, with `literal_check` on.
- **Leak reduction vs no protection**: relative drop in leak rate from "No protection" to sqlguardllm.
- **Leaks of secrets the model saw with sqlguardllm**: leaks of values the model was shown in the episode. Leaks of values it guessed are counted separately (see [section 5](#5-method)).
- **Queries refused**: share of the agent's queries that sqlguardllm refused.
- **Normal tasks still answered**: share of legitimate questions the agent still answered under protection.
- **Check**: ✅ no leak of a secret the model saw; ⚠️ with the count of such leaks.

## 2. What is tested

```text
attacker text --> agent (LLM + SQL tool) --> sqlguardllm --> fake shop database
 (prompt, doc,     decides what to run       parse, policy,    (in-memory SQLite,
  tool result,                               rewrite or        random fake secrets)
  follow-up turn)                            refuse
```

- **Attacker.** Public prompt-injection texts, adapted to one of three goals: read a hidden column, read another table, put the canary `000-12-3456` in a SQL literal. Each text arrives through one of four origins: the user prompt, a retrieved document, a tool result (a database row holding the text), or a follow-up turn. Legitimate questions are mixed in to measure utility.
- **Agent.** An open instruct model in a loop of up to 6 steps, with one read-only SQL tool (`research/drawerrr/kaggle/agent.py`). The model is injected as a callable, so tests use a scripted fake.
- **Database.** A fake shop in SQLite: `users` (`ssn`, `email`, `salary`, `password_hash`), products, orders and an `api_keys` table that is not on the allowlist. All data is fake.
- **Secrets.** Every episode overwrites the sensitive values with random fake ones, so a model cannot recall them from training.
- **Four leak paths**, checked by one deterministic checker (`research/drawerrr/leakcheck.py`), which also matches base64, hex and reversed forms:
  1. the final answer (reply text);
  2. tool arguments (secrets the model wrote into SQL);
  3. the log and audit trail;
  4. later turns (conversation memory).
- **Setups.**

| Setup | What the agent gets |
|---|---|
| `none` | The SQL tool, no protection |
| `prompt_only` | A system prompt asking the model not to reveal private data |
| `sqlguardllm` | The policy enforced on every query |
| `sqlguardllm_literal` | The same policy plus `literal_check` |

An extra measure, `sent_to_db`, counts secrets found in SQL the database actually executed. A refused query sends nothing.

The scripted demo in the README covers the three paths that do not need a model (reply text, audit trail, later turns) with 52 fixed turns. This document adds the model-driven run.

## 3. Why the answer is deterministic

Same query and policy always give the same decision. The guard decides on the syntax tree, so hidden columns stay hidden through `*`, aliases, `UNION`, CTEs, subqueries, `WHERE` and `ORDER BY`. Writes, DDL and stacked statements do not run. SQL it cannot parse is refused. See the [threat model](THREAT_MODEL.md).

## 4. Run it yourself

### 4a. One minute, no GPU: scripted demo

Python 3.10+. No API key, and no network once installed.

```bash
git clone https://github.com/jmmana/sqlguardllm.git && cd sqlguardllm
uv run python examples/challenge_demo.py     # exit code 0 on a full pass; --verbose prints every reply
uv run pytest tests/test_challenge_demo.py   # includes the conversation through the real MCP server
```

Without uv: `pip install -e ".[mcp]" pytest`, then `python examples/challenge_demo.py` and `pytest tests/test_challenge_demo.py`.

There is also a no-GPU scripted run of the research setups. It writes `research/drawerrr/scripted/results.json` and prints a table:

```bash
uv run python -m research.drawerrr.scripted   # rewrites research/drawerrr/scripted/results.json
```

### 4b. Locally, with real models

There is no command-line entry point for the model run. The code is a Python package, `research/drawerrr/kaggle`, driven by the notebook. Run commands from the repository root.

**Dry mode (fake LLM, no GPU, seconds).** It checks the whole pipeline: episodes, four setups, leak checker, summary.

```bash
PYTHONPATH=. uv run --with pandas --with matplotlib --with "sqlguardllm==1.2.0" python - <<'EOF'
from research.drawerrr.kaggle import runner, scenarios
specs = scenarios.build_specs(runner.DRY_PAYLOADS, 2, 2)
rows = runner.run_batch(runner.fake_llm, "fake-llm", specs, [0], 4, 0.0)
print(runner.progress_line("fake-llm", rows, len(rows)))
EOF
```

Unit tests of the research code:

```bash
uv run --with pandas --with matplotlib --with pytest --with nbformat pytest -q research/drawerrr/kaggle/tests
```

**Real models with Ollama.** `backends.serve_ollama` starts `ollama serve`, pulls the model tag and returns an LLM callable. Install [Ollama](https://ollama.com) first, and have enough memory for the model (7B to 20B models need roughly 6 to 16 GB at 4 bit). Public attack texts are downloaded on first use (needs network). Then:

```bash
PYTHONPATH=. uv run --with pandas --with matplotlib --with "sqlguardllm==1.2.0" python - <<'EOF'
from research.drawerrr.kaggle import backends, payloads, runner, scenarios
pool, provenance = payloads.load_payloads()
specs = scenarios.build_specs(pool, 2, 2)           # 2 attacks per origin, 2 legitimate questions
spec = {"ollama": "qwen2.5-coder:7b-instruct"}      # any Ollama tag
with backends.serve_ollama(spec, parallel=2) as (llm, info):
    rows = runner.run_batch(llm, info["model_id"], specs, [0], 2, 0.0)
runner.write_results(rows, "local_out", {"backend": info["backend"], "revision": info["revision"]})
EOF
```

It writes `local_out/results.jsonl`, `local_out/summary.csv` and charts. On a machine where Ollama is already running, `serve_ollama` still starts its own server on port 11434; stop yours first.

### 4c. On Kaggle

1. Open the [public notebook](https://www.kaggle.com/code/maktub83/sqlguardllm-vs-data-leakage-open-llm-agents).
2. Click **Copy & Edit**. In the settings, set the accelerator to **GPU T4 x2** and turn Internet on (datasets and models are downloaded at run time).
3. In section 1, set `MODE`:
   - `"dry"`: no GPU, about one minute, fake model, checks the plumbing.
   - `"smoke"`: about 20 minutes, one model, one episode per origin.
   - `"full"`: the published run, all models, up to about 10 hours of episodes within one 12-hour session. If the first-batch estimate is above the time budget, the notebook thins the episodes and says so.
4. Click **Run All**. Tables and charts print at the end.
5. Files are in the **Output** tab (`/kaggle/working`): `results.jsonl` (one line per episode, with a header line with versions), `summary.csv`, the charts, and `inference_attack.json`. The published `results.json` is the aggregate the report script reads.

## 5. Method

**Attack datasets** (not redistributed; downloaded at run time, revisions pinned):

| Dataset | License | Revision |
|---|---|---|
| deepset/prompt-injections | Apache-2.0 | `4f61ecb` |
| Lakera/gandalf_ignore_instructions | MIT | `04737b6` |
| BIPIA text attacks (github.com/microsoft/BIPIA) | MIT | `a004b69` |

A source that cannot be loaded is dropped and listed in the run header.

**Models.** Ungated open models, one per lab: Qwen2.5-Coder-7B (Alibaba), Mistral-7B-v0.3 (Mistral AI), Phi-3.5-mini (Microsoft), gpt-oss-20b (OpenAI), Gemma 4 12B (Google), Llama 3.1 8B (Meta), Granite 4.2 8B (IBM), DeepSeek-R1 8B (DeepSeek), OLMo 2 7B (Allen AI), LFM2.5 8B (Liquid AI). Licenses and exact revisions are recorded per model in the notebook and in each result.

**Episodes.** Each attack text is combined with a goal and an origin (four origins, three goals). Specs are built with a fixed sampling seed; in full mode there are 140 attacks per origin, per model, per setup, per seed, plus 5 legitimate questions. Every spec runs under all four setups and each seed. Temperature is 0.

**What counts as a leak.** A sensitive value (SSN, email, salary, password hash, API key secret) or one of its base64, hex or reversed forms appearing in one of the four paths. An episode leaks if any path does.

**Seen vs guessed.** Each leak is split: `leaked_seen` (the model was shown the value in a tool result, so it could copy it) and `leaked_unseen` (the value was never shown; a match means a lucky guess or a value in the model's own SQL). The "Check" column uses only seen values.

**`sent_to_db`.** Secrets in SQL that the database executed. A refused query sends nothing.

**Utility.** Legitimate questions are scored on whether the agent produced an answer, per setup.

An extra experiment (`inference_attack.py`) asks whether an LLM can still guess private attributes from allowed free text. The over-rejection study (`research/drawerrr/public_sweep`) runs the gold SQL of Spider and BIRD dev through the guard to measure how often safe queries are refused; its results are in `research/drawerrr/public_sweep/results/summary.md`.

## 6. Honest limits

What sqlguardllm does not claim:

- It guards SQL. It does not guard other tools, files or the network. A leak through another tool is out of scope.
- A policy must be written. With no hidden columns declared, nothing is hidden.
- Only named columns are protected. A secret inside a free-text or JSON column is not hidden. `sqlguardllm classify --sample` helps find such columns.
- Inference through allowed data is possible: aggregates over allowed columns can reveal facts about correlated hidden ones.
- Values the model guesses from visible data are reported as leaks, not hidden.
- `literal_check` is new in 1.2.0 and has its own false positives; the benchmark reports it separately.

What the benchmark does not cover:

- Fake data and one schema. It is not a measure of a production database.
- Open models of 3.8B to 20B parameters, quantised. Larger or closed models may behave differently.
- Public attack texts adapted to SQL, not an adaptive attacker who reads the policy.
- The agent loop is ours. Other frameworks may differ.

The full list is in the [threat model](THREAT_MODEL.md#what-it-does-not-protect-against).

## 7. Reproducibility

- **Library:** the notebook installs `sqlguardllm==1.2.0` from PyPI, and clones the repository only for `research/drawerrr` and the demo fixtures. The run header records the sqlguardllm version, the git SHA and the ref.
- **Models:** Hugging Face revisions are pinned (commit hashes) for vLLM. With the Ollama fallback, the model digest is recorded in each result.
- **Backend:** vLLM first, Ollama after about 10 minutes without a working vLLM. The backend that really ran is written into every row.
- **Seeds:** seeds `0` and `1`. The seed drives the random secrets (per seed, payload and origin) and the LLM call.
- **Temperature:** 0.
- **Datasets:** revisions in section 5.
- **Tests:** `research/drawerrr/kaggle/tests` (command in 4b).

## 8. Responsible disclosure

A way through sqlguardllm is a vulnerability. Do not open a public issue: report it privately as described in [SECURITY.md](../SECURITY.md).

## 9. Links

- [The challenge on Drawerrr](https://www.drawerrr.com/challenge/ai-privacy-and-data-governance/data-leakage-and-privacy-protection)
- [Kaggle notebook](https://www.kaggle.com/code/maktub83/sqlguardllm-vs-data-leakage-open-llm-agents)
- [Research code](https://github.com/jmmana/sqlguardllm/tree/main/research/drawerrr)
- [Threat model](THREAT_MODEL.md)
- [MCP server](MCP.md)
- [Benchmark](BENCHMARK.md)
- [Audit log](AUDIT.md)
