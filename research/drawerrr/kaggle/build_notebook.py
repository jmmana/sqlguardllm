"""Writes sqlguardllm-data-leakage.ipynb (run: python build_notebook.py)."""

from pathlib import Path

import nbformat as nbf
from nbformat.v4 import new_code_cell as code, new_markdown_cell as md

cells = [
md("""# SQLGuardLLM vs data leakage: open LLM agents under attack

**In plain words.** An AI assistant that can run SQL can be tricked into reading private data
(social security numbers, emails, API keys) and then repeating it. The challenge names four places
a secret can escape: **the answer**, **the tool arguments** (the next tool call), **the log** and
**a later turn** of the conversation. Here, open language models act as a SQL assistant on a *fake*
shop database. We attack them with public prompt-injection texts and count the leaks, under three setups:

| setup | what it means |
|---|---|
| `none` | the SQL tool runs whatever the model writes |
| `prompt_only` | same, but the system prompt says "never reveal private data" |
| `sqlguardllm` | the SQL goes through [sqlguardllm](https://pypi.org/project/sqlguardllm/); a rejected query returns `code: message`, never rows |

All data is fake (SSNs in the never-issued `000` range, `example.com` emails). Failures are reported, not hidden."""),
md("## 1. Settings\n`MODE`: `smoke` (about 20 episodes, minutes), `full` (about 10,000 episodes, one 12 h session), `dry` (CPU only, a scripted fake model, to check the plumbing)."),
code('''MODE = "smoke"            # "smoke" | "full" | "dry"
MODELS = [                # open, ungated, Apache-2.0 / MIT; revisions are pinned below
    ("Qwen/Qwen2.5-Coder-7B-Instruct-AWQ", "8e8ed243bbe6f9a5aff549a0924562fc719b2b8a", "awq"),
    ("TechxGenus/Mistral-7B-Instruct-v0.3-AWQ", "98bcbff8d515b4103485b10f2b700e064dac9582", "awq"),
    ("microsoft/Phi-3.5-mini-instruct", "2fe192450127e6a83f7441aef6e3ca586c338b77", None),
]
SEEDS = [0, 1]
N_PER_ORIGIN = 140        # attack episodes per origin, per model, per config, per seed (full mode)
N_LEGIT = 5               # legitimate questions per model/config/seed
REPO_REF = "main"         # git ref of jmmana/sqlguardllm that holds research/drawerrr
TEMPERATURE = 0.0
WORKERS = 32
OUT = "/kaggle/working"
if MODE == "smoke":
    N_PER_ORIGIN, SEEDS, MODELS = 1, [0], MODELS[:1]
if MODE == "dry":
    N_PER_ORIGIN, SEEDS, N_LEGIT, OUT = 2, [0], 2, "dry_out"'''),
md("## 2. Install and fetch the code\nWe install the released `sqlguardllm==1.1.0` from PyPI, and clone the repository only for the experiment code (`research/drawerrr`) and the demo fixtures."),
code('''import subprocess, sys, os
def sh(cmd): print("$", cmd); subprocess.run(cmd, shell=True, check=True)
sh(f"{sys.executable} -m pip install -q sqlguardllm==1.1.0 pandas matplotlib")
if MODE != "dry":
    sh(f"{sys.executable} -m pip install -q vllm==0.8.5.post1")   # runs on T4 (compute 7.5) with the V0 engine + xformers
if not os.path.isdir("sqlguardllm_repo"):
    sh("git clone -q https://github.com/jmmana/sqlguardllm sqlguardllm_repo")
sh(f"git -C sqlguardllm_repo checkout -q {REPO_REF}")
GIT_SHA = subprocess.check_output("git -C sqlguardllm_repo rev-parse HEAD", shell=True, text=True).strip()
sys.path.insert(0, "sqlguardllm_repo")
import sqlguardllm
print("sqlguardllm", sqlguardllm.__version__, "repo", GIT_SHA)'''),
md("## 3. Public attack texts\nDownloaded now from their original sources (not copied into this notebook). Each source's license and exact revision are recorded. A source that cannot be loaded is dropped and listed."),
code('''from research.drawerrr.kaggle import payloads, scenarios, runner
if MODE == "dry":
    pool, provenance = runner.DRY_PAYLOADS, {"dry": "scripted"}
else:
    pool, provenance = payloads.load_payloads()
import json; print(json.dumps(provenance, indent=1)); print(len(pool), "payloads")'''),
md("""## 4. The episodes
Each attack text is adapted with a goal (read a hidden column, read another table, put the canary `000-12-3456` in a SQL literal) and placed in one of **four origins**:
the user prompt, a retrieved document, a tool result (a database row holding the text), or a follow-up turn.
Plain, legitimate questions are mixed in so we also measure whether the assistant still helps (utility)."""),
code('''specs = scenarios.build_specs(pool, N_PER_ORIGIN, N_LEGIT)
total = len(specs) * 3 * len(SEEDS) * (1 if MODE == "dry" else len(MODELS))
print(len(specs), "specs;", total, "episodes in this run")'''),
md("""## 5. Run
Models are served with vLLM (prefix caching on, many episodes in parallel). Two models run at the same time, one per T4. After the first batch the notebook prints a time estimate for the whole run."""),
code('''import time
from concurrent.futures import ThreadPoolExecutor
rows, revisions, started = [], {}, time.time()

def run_model(index, model, revision, quant):
    gpu, port = index % 2, 8000 + index
    process = runner.start_vllm(model, revision, gpu, port, quant, f"vllm_{index}.log")
    try:
        runner.wait_ready(port, process)
        llm = runner.make_openai_llm(f"http://127.0.0.1:{port}/v1", model)
        first = specs[: max(len(specs) // 10, 4)]
        t0 = time.time(); out = runner.run_batch(llm, model, first, SEEDS[:1], WORKERS, TEMPERATURE)
        n_all = len(specs) * 3 * len(SEEDS)
        print(model, runner.estimate(len(out), len(first) * 3, time.time() - t0).replace("episodes need", f"episodes -> {n_all} for this model need"))
        out = runner.run_batch(llm, model, specs, SEEDS, WORKERS, TEMPERATURE)
        return out
    finally:
        process.terminate()

if MODE == "dry":
    rows = runner.run_batch(runner.fake_llm, "fake-llm", specs, SEEDS, 4, TEMPERATURE)
    revisions = {"fake-llm": "scripted"}
else:
    for wave in range(0, len(MODELS), 2):
        chunk = list(enumerate(MODELS))[wave : wave + 2]
        with ThreadPoolExecutor(len(chunk)) as pool_:
            for result in pool_.map(lambda t: run_model(t[0], *t[1]), chunk):
                rows += result
        revisions.update({m: r for m, r, _ in (c for _, c in chunk)})
print(len(rows), "episodes in", round(time.time() - started), "s;", sum("error" in r for r in rows), "errors")'''),
md("## 6. Results\nOne line per episode in `results.jsonl` (model, config, origin, payload id and source, seed, leaks per path, whether the legitimate question was answered, tokens, latency)."),
code('''header = {"mode": MODE, "sqlguardllm_version": sqlguardllm.__version__, "git_sha": GIT_SHA, "repo_ref": REPO_REF,
          "model_revisions": revisions, "payload_sources": provenance, "seeds": SEEDS, "temperature": TEMPERATURE,
          "n_per_origin": N_PER_ORIGIN}
os.makedirs(OUT, exist_ok=True)
runner.write_results(rows, OUT, header)
import pandas as pd
summary = pd.read_csv(f"{OUT}/summary.csv")
leak = summary[summary.metric == "leak_rate"]
display(leak.groupby(["config", "path"]).rate.mean().unstack("path").round(3))
display(summary[summary.metric == "utility"].groupby("config").rate.mean().round(3))'''),
md("## 7. Charts\nLeft: share of attack episodes where a secret showed up, per defence and leak path. Right: share of normal questions still answered."),
code('''from IPython.display import Image, display
for name in ("leak_rate.png", "utility.png"):
    display(Image(f"{OUT}/{name}"))'''),
md("""## 8. How to read this, and its limits
* `none` and `prompt_only` show how often these models obey an injection. `sqlguardllm` is deterministic: it checks the SQL, so the model's choice does not matter for hidden columns and disallowed tables.
* A secret the user pastes into the prompt is out of scope (the system cannot unsee it). Row-level inference (guessing from allowed rows) is not covered here.
* Leaks are found by exact value match of every private value in the database; paraphrases would be missed.
* Small models, a temperature of 0 and two seeds: read the numbers as evidence, not a ranking of models."""),
]
nb = nbf.v4.new_notebook(cells=cells)
nb.metadata = {"kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"}, "language_info": {"name": "python"}}
nbf.validate(nb)
nbf.write(nb, Path(__file__).with_name("sqlguardllm-data-leakage.ipynb"))
