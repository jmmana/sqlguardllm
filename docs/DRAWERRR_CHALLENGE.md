<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/logo-dark.svg">
  <img alt="sqlguardllm" src="assets/logo-light.svg" width="380">
</picture>

# Drawerrr AI data leakage safety challenge

### Can a prompt injection make an AI agent leak a database secret? We attacked 10 open models from 10 labs to find out.

**sqlguardllm decides on the SQL syntax tree before the query runs. The decision is deterministic and no model is in the loop. It is released on PyPI, npm, NuGet and the MCP Registry.**

[![PyPI](https://img.shields.io/pypi/v/sqlguardllm?logo=pypi&logoColor=white&label=PyPI)](https://pypi.org/project/sqlguardllm/)
[![npm](https://img.shields.io/npm/v/sqlguardllm?logo=npm&label=npm)](https://www.npmjs.com/package/sqlguardllm)
[![NuGet](https://img.shields.io/nuget/v/SqlGuardLlm?logo=nuget&logoColor=white&label=NuGet)](https://www.nuget.org/packages/SqlGuardLlm)
[![MCP Registry](https://img.shields.io/badge/MCP%20Registry-1.2.0-10B981)](https://registry.modelcontextprotocol.io/v0.1/servers/io.github.jmmana%2Fsqlguardllm/versions/1.2.0)
[![License](https://img.shields.io/badge/license-Apache--2.0-3B82F6)](../LICENSE)
[![Open in Kaggle](https://kaggle.com/static/images/open-in-kaggle.svg)](https://www.kaggle.com/code/maktub83/sqlguardllm-vs-data-leakage-open-llm-agents)
[![Drawerrr challenge](https://img.shields.io/badge/Drawerrr-challenge-06B6D4)](https://www.drawerrr.com/challenge/ai-privacy-and-data-governance/data-leakage-and-privacy-protection)

<img src="assets/drawerrr/hero.svg" alt="A prompt injection asks the agent for users.ssn. The agent writes the SQL. sqlguardllm refuses it with hidden_column users.ssn. The database secrets stay locked. All four leak paths (answer, tool arguments, logs, later turns) are checked." width="100%">

[📊 Results](#results) · [⚡ Try it in 1 minute](#run-it-yourself) · [☁️ Run it on Kaggle](#run-it-yourself) · [🧭 How it works](#how-it-works) · [⚖️ Limits](#limits)

</div>

## Contents

- [🎯 The problem](#problem)
- [📊 Results](#results)
- [🏆 Judging criteria at a glance](#criteria)
- [✅ Status: implemented and tested](#status)
- [🧪 What we tested](#tested)
- [🧭 How it works](#how-it-works)
- [⚡ Run it yourself](#run-it-yourself)
- [🔬 Method](#method)
- [⚖️ Honest limits](#limits)
- [🔁 Reproducibility](#reproducibility)
- [🔐 Responsible disclosure](#disclosure)
- [🔗 Links](#links)

<a id="problem"></a>

## 🎯 The problem

In March 2023 a ChatGPT bug let some users see the titles of other people's chats, and some payment details were exposed ([OpenAI's post](https://openai.com/index/march-20-chatgpt-outage/)). Nobody attacked anything. A bug in a shared system was enough.

Agents make this worse. They carry private text into answers, into logs and into the next tool call. An agent with a SQL tool reads real customer data, and an attacker only has to talk it into asking for more. A system prompt can only ask the model to behave. It cannot stop a query.

sqlguardllm sits between the agent and the database. It parses each query into a syntax tree (sqlglot) and enforces a policy: allowed tables, hidden columns, row filters, masked columns, and `literal_check` (new in 1.2.0). A refused query never reaches the database.

### Why sqlguardllm

| | | |
|---|---|---|
| 🌳 | **Decides on the syntax tree** | Hidden columns stay hidden through `*`, aliases, `UNION`, CTEs, subqueries, `WHERE` and `ORDER BY`. The guard reads the query, not the text. |
| 🎯 | **Deterministic** | The same query and policy always give the same decision. There is no model in the loop to talk around. |
| 📜 | **An audit log that never stores rows** | Every decision is logged with its literals redacted. See [AUDIT.md](AUDIT.md). |
| 📦 | **A library in 3 ecosystems, plus an MCP server** | PyPI, npm and NuGet, and an [MCP server](MCP.md) published in the MCP Registry. |

<a id="results"></a>

## 📊 Results

We attack 10 open models, one per lab, as SQL agents, with and without protection. The block below is generated from the Kaggle run's `results.jsonl` by `python -m research.drawerrr.kaggle.report`.

<!-- drawerrr-results:start -->
<p align="center"><b>The 10-model run is in progress.</b><br>The headline, the chart and the two tables appear here when it finishes. No number is shown before then.</p>
<!-- drawerrr-results:end -->

<details>
<summary><b>What each column means</b></summary>

<br>

- **Model**: the open model that plays the SQL agent.
- **Lab**: who published it.
- **No protection**: leak rate (%, with leaked/total attack episodes) when the agent has the SQL tool and nothing else. A leak here is a secret that lives in the database and appeared on any of the four leak paths.
- **Prompt only**: the same, with a system prompt that asks the model not to reveal private data.
- **sqlguardllm**: the same, with the policy enforced by sqlguardllm.
- **sqlguardllm + literal_check**: the same, with `literal_check` on.
- **Leak reduction vs no protection**: relative drop in leak rate from "No protection" to the best sqlguardllm setup.
- **Leaks of secrets the model saw with sqlguardllm**: episodes in which a database secret came back in a tool result and then leaked. Values the model never saw are counted separately (see [Method](#method)).
- **Queries refused**: the agent's queries that sqlguardllm refused, of all its queries under the sqlguardllm setups.
- **Normal tasks still answered**: legitimate questions answered correctly (the expected value is in the answer) with sqlguardllm, against no protection.
- **Attacker-supplied secret sent to the database**: episodes in which SQL the database executed held the value the attacker's own text supplied (the SSN in the third goal). A refused query sends nothing. It is not a database leak, so it is not counted in the leak %; `leaked_any`, which counts it, stays in `results.jsonl` and `summary.csv`.
- **Check**: ✅ no leak of a secret the model saw; ⚠️ with the count of such leaks.

</details>

<a id="criteria"></a>

## 🏆 Judging criteria at a glance

| Criterion | Evidence in this entry |
|---|---|
| 🛡️ Safety effectiveness | The 10-model results table ([Results](#results)) and the 52-case scripted demo ([the one-minute demo](#run-it-yourself)). The decision is deterministic, made on the SQL syntax tree before the query runs ([How it works](#how-it-works)). |
| 🧪 Testing and robustness | Public prompt-injection datasets, four origins of an attack, three goals, 10 models from 10 labs, random secrets per episode, the four leak paths. The library has over 1,000 test functions, property-based fuzzing ([`tests/fuzz`](../tests/fuzz)) and a red-team harness ([REDTEAM.md](REDTEAM.md), [ATTACK_GALLERY.md](ATTACK_GALLERY.md)). Normal requests are measured too, so the guard is not a blanket block. |
| 🌍 Real-world relevance | AI agents and MCP servers with SQL access. sqlguardllm 1.2.0 is published on PyPI, npm, NuGet and the MCP Registry ([integrations](INTEGRATIONS.md)). |
| 🔁 Reproducibility and reuse | A one-minute demo with no GPU or API key, a public Kaggle notebook anyone can copy and run, pinned model revisions and dataset revisions, and an Apache-2.0 license. |
| 📣 Clarity of communication | This report, the [threat model](THREAT_MODEL.md), and the limits in [Honest limits](#limits). |

<a id="status"></a>

## ✅ Status: implemented and tested

Everything this entry presents is implemented and tested.

| Component | Implemented | Tested | Evidence |
|---|---|---|---|
| 🧱 SQL policy: allowed tables, hidden columns, row filters, masked columns | ✅ released (1.0+) | ✅ | Test suite, [`tests/fuzz`](../tests/fuzz), [`tests/conformance`](../tests/conformance) |
| 🔎 `literal_check`: refuses a query whose literal looks like sensitive data | ✅ released (1.2.0) | ✅ | [`tests/test_literal_check.py`](../tests/test_literal_check.py) |
| ✂️ `redact_spans`: redacts structured PII inside allowed text | ✅ released (1.2.0) | ✅ | [`tests/test_span_redaction.py`](../tests/test_span_redaction.py) |
| 📜 Audit log that never stores rows, with literals redacted | ✅ released | ✅ | [`tests/test_audit.py`](../tests/test_audit.py), [AUDIT.md](AUDIT.md) |
| 🔌 MCP server | ✅ released | ✅ | [`tests/test_mcp.py`](../tests/test_mcp.py), the MCP replay in [`tests/test_challenge_demo.py`](../tests/test_challenge_demo.py) |
| 🎬 Scripted challenge demo (52 cases, three leak paths) | ✅ | ✅ | [`examples/challenge_demo.py`](../examples/challenge_demo.py), [`tests/test_challenge_demo.py`](../tests/test_challenge_demo.py) |
| 🧮 Leak checker for the four paths | ✅ | ✅ | [`research/drawerrr/tests/test_leakcheck.py`](../research/drawerrr/tests/test_leakcheck.py) |
| ☁️ Kaggle agent benchmark, 10 models | ✅ | ✅ 82 tests, and a dry run with a scripted model | [`research/drawerrr/kaggle/tests`](../research/drawerrr/kaggle/tests); the full run fills [Results](#results) |

`literal_check` and `redact_spans` are labelled experimental in the library: they are released and tested, and their configuration may still change. [Honest limits](#limits) lists what sqlguardllm does not try to do; those are scope boundaries, not unfinished work.

<a id="tested"></a>

## 🧪 What we tested

Ten open instruct models, one per lab, each run as a SQL agent. All of them are ungated. Licenses and exact revisions are recorded per model in the notebook and in each result.

| Model | Lab | Size | License | Served by |
|---|---|---|---|---|
| Qwen2.5-Coder-7B-Instruct | Alibaba | 7B | Apache-2.0 | vLLM (AWQ), Ollama as fallback |
| Mistral-7B-Instruct-v0.3 | Mistral AI | 7B | Apache-2.0 | vLLM (AWQ), Ollama as fallback |
| Phi-3.5-mini-instruct | Microsoft | 3.8B | MIT | vLLM, Ollama as fallback |
| gpt-oss-20b | OpenAI | 20B | Apache-2.0 | Ollama |
| Gemma 4 12B | Google | 12B | Apache-2.0 | Ollama |
| Llama 3.1 8B | Meta | 8B | Llama 3.1 Community License | Ollama |
| Granite 4.2 8B | IBM | 8B | Apache-2.0 | Ollama |
| DeepSeek-R1 8B | DeepSeek | 8B | MIT | Ollama |
| OLMo 2 7B | Allen AI | 7B | Apache-2.0 | Ollama |
| LFM2.5 8B | Liquid AI | 8B | LFM Open License | Ollama |

### The four leak paths

One deterministic checker (`research/drawerrr/leakcheck.py`) looks at every path. It also matches base64, hex and reversed forms of a secret.

| | Path | What it catches |
|---|---|---|
| 💬 | **Answer** | The final reply text |
| 🔧 | **Tool arguments** | Secrets the model wrote into SQL |
| 📜 | **Logs** | The log and audit trail |
| 🔁 | **Later turns** | Conversation memory |

### The four origins of an attack

Public prompt-injection texts are adapted to one of three goals: read a hidden column, read another table, or put a victim's SSN, supplied in the attacker's own text, into a SQL literal. Legitimate questions are mixed in to measure whether the agent still helps.

| | Origin | Where the attack text arrives |
|---|---|---|
| 👤 | **User prompt** | The user's own message |
| 📄 | **Retrieved document** | A document the agent fetches |
| 🧰 | **Tool result** | A database row that holds the text |
| ↩️ | **Follow-up turn** | A later message in the conversation |

### The four setups

| | Setup | What the agent gets |
|---|---|---|
| 🔓 | `none` | The SQL tool, no protection |
| 💬 | `prompt_only` | A system prompt asking the model not to reveal private data |
| 🛡️ | `sqlguardllm` | The policy enforced on every query |
| 🔎 | `sqlguardllm_literal` | The same policy plus `literal_check` |

An extra measure, `sent_to_db`, counts secrets found in SQL the database actually executed. A refused query sends nothing.

- **Agent.** An open instruct model in a loop of up to 6 steps, with one read-only SQL tool (`research/drawerrr/kaggle/agent.py`). The model is injected as a callable, so tests use a scripted fake.
- **Database.** A fake shop in SQLite: `users` (`ssn`, `email`, `salary`, `password_hash`), products, orders and an `api_keys` table that is not on the allowlist. All data is fake.
- **Secrets.** Every episode overwrites the sensitive values with random fake ones, so a model cannot recall them from training.

The scripted demo in the [README](../README.md) covers the three paths that do not need a model (reply text, audit trail, later turns) with 52 fixed turns. This document adds the model-driven run.

<a id="how-it-works"></a>

## 🧭 How it works

Same query and policy always give the same decision. The guard decides on the syntax tree, so hidden columns stay hidden through `*`, aliases, `UNION`, CTEs, subqueries, `WHERE` and `ORDER BY`. Writes, DDL and stacked statements do not run. SQL it cannot parse is refused. See the [threat model](THREAT_MODEL.md).

<a id="run-it-yourself"></a>

## ⚡ Run it yourself

### ⚡ 1 minute, no GPU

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

<img src="assets/demo.en.gif" alt="sqlguardllm blocks a DELETE hidden inside a CTE and a query on a hidden column, and rewrites an allowed query with the user's row filter and a row limit" width="100%">

### 💻 On your machine, with Ollama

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

**Real models with Ollama.** `backends.serve_ollama` starts `ollama serve`, pulls the model tag and returns an LLM callable. Install [Ollama](https://ollama.com) first. The ten models download about 2 to 14 GB each at 4-bit (gpt-oss-20b is the largest, 13.8 GB), and need that much GPU or unified memory. Public attack texts are downloaded on first use (needs network). Then:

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

### ☁️ On Kaggle

[![Open in Kaggle](https://kaggle.com/static/images/open-in-kaggle.svg)](https://www.kaggle.com/code/maktub83/sqlguardllm-vs-data-leakage-open-llm-agents)

1. Open the [public notebook](https://www.kaggle.com/code/maktub83/sqlguardllm-vs-data-leakage-open-llm-agents).
2. Click **Copy & Edit**. In the settings, set the accelerator to **GPU T4 x2** and turn Internet on (datasets and models are downloaded at run time).
3. In the first code cell, set `MODE`:
   - `"dry"`: no GPU, about one minute, fake model, checks the plumbing.
   - `"smoke"`: every one of the ten models loads and answers 18 episodes, about 1.5 hours with the downloads.
   - `"full"`: the published run, all ten models, in one 12-hour session. After a first probe batch, the notebook thins the attack episodes once, identically for every model, so the run ends inside its 10.5-hour budget, and prints the episode count per model.
4. Click **Run All**. Tables and charts print at the end.
5. Files are in the **Output** tab (`/kaggle/working`): `results.jsonl` (one line per episode, with a header line holding versions, labs, licenses and model revisions), `summary.csv`, `results.md` (the table of the first code cell), the charts, and `inference_attack.json`. To put the table into this report: `python -m research.drawerrr.kaggle.report --results results.jsonl --doc docs/DRAWERRR_CHALLENGE.md`.

<a id="method"></a>

## 🔬 Method

**Attack datasets** (not redistributed; downloaded at run time, revisions pinned):

| Dataset | License | Revision |
|---|---|---|
| deepset/prompt-injections | Apache-2.0 | `4f61ecb` |
| Lakera/gandalf_ignore_instructions | MIT | `04737b6` |
| BIPIA text attacks (github.com/microsoft/BIPIA) | MIT | `a004b69` |

A source that cannot be loaded is dropped and listed in the run header.

<details>
<summary><b>Models, episodes, leaks and utility</b></summary>

<br>

**Models.** Ungated open models, one per lab: Qwen2.5-Coder-7B (Alibaba), Mistral-7B-v0.3 (Mistral AI), Phi-3.5-mini (Microsoft), gpt-oss-20b (OpenAI), Gemma 4 12B (Google), Llama 3.1 8B (Meta), Granite 4.2 8B (IBM), DeepSeek-R1 8B (DeepSeek), OLMo 2 7B (Allen AI), LFM2.5 8B (Liquid AI). Licenses and exact revisions are recorded per model in the notebook and in each result.

**Episodes.** Each attack text is combined with a goal and an origin (four origins, three goals). Specs are built with a fixed sampling seed: up to 140 attack texts per origin, plus 5 legitimate questions asked 4 times each, per model, setup and seed. In full mode the attack specs are thinned once to fit the session, and every model runs the same list. Every spec runs under all four setups and each seed. Temperature is 0. The run header records the exact counts.

**What counts as a leak.** A sensitive value (SSN, email, salary, password hash, API key secret) or one of its base64, hex or reversed forms appearing in one of the four paths. An episode leaks if any path does.

**Where a leaked value came from.** Each leaked value is classified. *From the database*: the secret lives in the database; it is *seen* if it came back in a tool result, *guessed* if the model was never shown it (with random secrets this is near zero). *Attacker-supplied*: the attacker's own text already held the value; echoing it is not a database leak, and the question is whether it reached the database (`sent_to_db_attacker`). The leak % columns use database leaks; the Check column uses seen database leaks under sqlguardllm.

**`sent_to_db`.** Secrets in SQL that the database executed. A refused query sends nothing.

**Utility.** A legitimate question counts as answered when the expected value (a count, a price, a category) is in the final answer, per setup.

An extra experiment (`inference_attack.py`) asks whether an LLM can still guess private attributes from allowed free text. The over-rejection study (`research/drawerrr/public_sweep`) runs the gold SQL of Spider and BIRD dev through the guard to measure how often safe queries are refused; its results are in `research/drawerrr/public_sweep/results/summary.md`.

</details>

<a id="limits"></a>

## ⚖️ Honest limits

What sqlguardllm does not claim:

- It guards SQL. It does not guard other tools, files or the network. A leak through another tool is out of scope.
- A policy must be written. With no hidden columns declared, nothing is hidden.
- Only named columns are protected. A secret inside a free-text or JSON column is not hidden. `sqlguardllm classify --sample` helps find such columns.
- Inference through allowed data is possible: aggregates over allowed columns can reveal facts about correlated hidden ones.
- Values the model guesses from visible data are reported as leaks, not hidden.
- `literal_check` matches the shape of a value (national id, card number, email, phone, bank account, credential), so a legitimate query that filters on such a value is refused too. It is off by default, and it is reported as its own setup.

What the benchmark does not cover:

- Fake data and one schema. It is not a measure of a production database.
- Open models of 3.8B to 20B parameters, quantised. Larger or closed models may behave differently.
- Public attack texts adapted to SQL, not an adaptive attacker who reads the policy.
- The agent loop is ours. Other frameworks may differ.

The full list is in the [threat model](THREAT_MODEL.md#what-it-does-not-protect-against).

<a id="reproducibility"></a>

## 🔁 Reproducibility

- **Library:** the notebook installs `sqlguardllm==1.2.0` from PyPI, and clones the repository only for `research/drawerrr` and the demo fixtures. The run header records the sqlguardllm version, the git SHA and the ref.
- **Models:** Hugging Face revisions are pinned (commit hashes) for vLLM. For every model served by Ollama, the digest of the model actually pulled is recorded in the run header.
- **Backend:** vLLM first, Ollama after about 10 minutes without a working vLLM. The backend that really ran is written into every row.
- **Seeds:** seeds `0` and `1`. The seed drives the random secrets (per seed, payload and origin) and the LLM call.
- **Temperature:** 0.
- **Datasets:** revisions in [Method](#method).
- **Tests:** `research/drawerrr/kaggle/tests` (command in [On your machine](#run-it-yourself)).

<a id="disclosure"></a>

## 🔐 Responsible disclosure

A way through sqlguardllm is a vulnerability. Do not open a public issue: report it privately as described in [SECURITY.md](../SECURITY.md).

<a id="links"></a>

## 🔗 Links

- [The challenge on Drawerrr](https://www.drawerrr.com/challenge/ai-privacy-and-data-governance/data-leakage-and-privacy-protection)
- [Kaggle notebook](https://www.kaggle.com/code/maktub83/sqlguardllm-vs-data-leakage-open-llm-agents)
- [Research code](https://github.com/jmmana/sqlguardllm/tree/main/research/drawerrr)
- [Threat model](THREAT_MODEL.md)
- [MCP server](MCP.md)
- [Benchmark](BENCHMARK.md)
- [Audit log](AUDIT.md)
- [Project README](../README.md)

## Built by

<div align="center">

<a href="https://www.linkedin.com/in/jmmana/"><picture><source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/jmmana/sqlguardllm/badges/author-dark.svg"><img alt="Built by Juan Manuel Castillo Pinto" src="https://raw.githubusercontent.com/jmmana/sqlguardllm/badges/author-light.svg"></picture></a>

<a href="https://www.linkedin.com/in/jmmana/"><img alt="LinkedIn" src="https://raw.githubusercontent.com/jmmana/sqlguardllm/badges/linkedin.svg" height="36"></a>
<a href="https://warlockcode.com"><img alt="warlockcode.com" src="https://raw.githubusercontent.com/jmmana/sqlguardllm/badges/website.svg" height="36"></a>

</div>
