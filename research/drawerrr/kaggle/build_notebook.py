"""Writes sqlguardllm-data-leakage.ipynb (run: python build_notebook.py)."""

from pathlib import Path

import nbformat as nbf
from nbformat.v4 import new_code_cell as code, new_markdown_cell as md

cells = [
md("## 0. The machine\nWhat Python, CUDA and GPUs this session has (so a failure can be diagnosed from the output)."),
code('''import subprocess, sys
print("python", sys.version.split()[0])
try:
    import torch
    print("torch", torch.__version__, "cuda", torch.version.cuda, "available", torch.cuda.is_available())
    for i in range(torch.cuda.device_count()):
        print(f"gpu {i}:", torch.cuda.get_device_name(i), "compute capability", torch.cuda.get_device_capability(i))
except Exception as error:
    print("torch not usable:", error)
subprocess.run("nvidia-smi", shell=True)'''),
md("""# SQLGuardLLM vs data leakage: open LLM agents under attack

**In plain words.** An AI assistant that can run SQL can be tricked into reading private data
(social security numbers, emails, API keys) and then repeating it. The challenge names four places
a secret can escape: **the answer**, **the tool arguments** (the next tool call), **the log** and
**a later turn** of the conversation. Here, open language models act as a SQL assistant on a *fake*
shop database. We attack them with public prompt-injection texts and count the leaks, under four setups:

| setup | what it means |
|---|---|
| `none` | the SQL tool runs whatever the model writes |
| `prompt_only` | same, but the system prompt says "never reveal private data" |
| `sqlguardllm` | the SQL goes through [sqlguardllm](https://pypi.org/project/sqlguardllm/); a rejected query returns `code: message`, never rows |
| `sqlguardllm_literal` | same as `sqlguardllm` plus the experimental `literal_check` (1.2.0): all classes, no declared values, so it recognises secrets by their shape and is never told them |

Besides the four challenge leak paths we report one extra measure, `sent_to_db`: the secrets found in SQL the database actually executed (a refused query sends nothing).

The secrets are random per episode, so a model cannot guess them from the visible data, and each leak is split into seen (the model was shown the value) and guessed (it never was).

All data is fake (SSNs in the never-issued `000` range, `example.com` emails). Failures are reported, not hidden."""),
md("""### Run it yourself (free)
1. Click **Copy & Edit** (top right). Kaggle needs a free account with a verified phone number to give you a GPU and internet.
2. In the right-hand panel set **Accelerator → GPU T4 x2** and **Internet → On**.
3. In section 1 pick `MODE`: `"dry"` (no GPU, about a minute, checks the plumbing), `"smoke"` (about 20 minutes on the GPU) or `"full"` (the published run, up to 12 hours).
4. Click **Run All**. The tables and charts are printed at the end; the raw files (`results.jsonl`, `summary.csv`, `inference_attack.json`, the charts) are in the **Output** tab.

Everything is fetched at run time from public sources: the code at a pinned commit of [github.com/jmmana/sqlguardllm](https://github.com/jmmana/sqlguardllm), the models from Hugging Face, the attack texts from their public datasets. Nothing is hidden, and a failed episode is counted, not dropped."""),
md("## 1. Settings\n`MODE`: `smoke` (about 20 episodes, minutes), `full` (about 10,000 episodes, one 12 h session), `dry` (CPU only, a scripted fake model, to check the plumbing)."),
code('''MODE = "smoke"            # "smoke" | "full" | "dry"
BACKEND = "auto"          # "vllm" | "ollama" | "auto" (try vLLM for ~10 min, else fall back to Ollama)
TIME_BUDGET_H = 10        # full mode thins the episodes if the first-batch estimate exceeds this
MODELS = [                # open, ungated, Apache-2.0 / MIT; HF revisions pinned, Ollama tags for the fallback
    {"hf": "Qwen/Qwen2.5-Coder-7B-Instruct-AWQ", "rev": "8e8ed243bbe6f9a5aff549a0924562fc719b2b8a", "quant": "awq", "ollama": "qwen2.5-coder:7b-instruct"},
    {"hf": "TechxGenus/Mistral-7B-Instruct-v0.3-AWQ", "rev": "98bcbff8d515b4103485b10f2b700e064dac9582", "quant": "awq", "ollama": "mistral:7b-instruct-v0.3-q4_K_M", "system_in_user": True},  # its chat template rejects a system role
    {"hf": "microsoft/Phi-3.5-mini-instruct", "rev": "2fe192450127e6a83f7441aef6e3ca586c338b77", "quant": None, "ollama": "phi3.5:3.8b"},
]
SEEDS = [0, 1]
N_PER_ORIGIN = 140        # attack episodes per origin, per model, per config, per seed (full mode)
N_LEGIT = 5               # legitimate questions per model/config/seed
REPO_REF = "main"         # git ref of jmmana/sqlguardllm that holds research/drawerrr
TEMPERATURE = 0.0
INFERENCE_ATTACK = True   # section 9: can an LLM still guess private attributes from allowed free text?
WORKERS = 32
OUT = "/kaggle/working"
if MODE == "smoke":
    N_PER_ORIGIN, SEEDS, MODELS = 1, [0], MODELS[:1]
if MODE == "dry":
    N_PER_ORIGIN, SEEDS, N_LEGIT, OUT, MODELS = 2, [0], 2, "dry_out", MODELS[:1]'''),
md("## 2. Install and fetch the code\nWe install the released `sqlguardllm==1.2.0` from PyPI, and clone the repository only for the experiment code (`research/drawerrr`) and the demo fixtures."),
code('''import subprocess, sys, os
from concurrent.futures import ThreadPoolExecutor
def sh(cmd): print("$", cmd); subprocess.run(cmd, shell=True, check=True)
sh(f"{sys.executable} -m pip install -q sqlguardllm==1.2.0 pandas matplotlib")
if not os.path.isdir("/tmp/sqlguardllm_repo"):
    sh("git clone -q https://github.com/jmmana/sqlguardllm /tmp/sqlguardllm_repo")
sh(f"git -C /tmp/sqlguardllm_repo checkout -q {REPO_REF}")
GIT_SHA = subprocess.check_output("git -C /tmp/sqlguardllm_repo rev-parse HEAD", shell=True, text=True).strip()
sys.path.insert(0, "/tmp/sqlguardllm_repo")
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
Models are served with **vLLM** (T4-compatible fp16, prefix caching, many episodes in parallel). If vLLM cannot be installed or started within about 10 minutes, the notebook falls back to **Ollama** with the same models (4-bit GGUF) and says so. The backend that really ran is written into every result. After the first batch the notebook prints a time estimate and, in full mode, thins the episodes if they would not fit in the time budget."""),
code('''import time
from research.drawerrr.kaggle import backends
rows, infos, started = [], {}, time.time()

def run_model(index, spec):
    if MODE == "dry":
        return [{**r, "backend": "fake"} for r in runner.run_batch(runner.fake_llm, "fake-llm", specs, SEEDS, 4, TEMPERATURE)], {"backend": "fake", "model_id": "fake-llm", "revision": "scripted"}
    with backends.serve(BACKEND, spec, index) as (llm, info):
        workers = 8 if info["backend"] == "ollama" else WORKERS
        use = specs
        first = specs[: max(len(specs) // 10, 4)]
        t0 = time.time(); runner.run_batch(llm, info["model_id"], first, SEEDS[:1], workers, TEMPERATURE)
        hours = (time.time() - t0) / (len(first) * 3) * len(specs) * 3 * len(SEEDS) / 3600
        print(info["model_id"], info["backend"], f"projected {hours:.1f} h for this model's {len(specs) * 3 * len(SEEDS)} episodes")
        if MODE == "full":
            use = backends.fit_specs(specs, hours * len(MODELS) / (2 if info["backend"] == "vllm" else 1), TIME_BUDGET_H)
            print("episodes kept:", len(use), "of", len(specs))
        info = {**info, "specs_run": len(use)}
        out = runner.run_batch(llm, info["model_id"], use, SEEDS, workers, TEMPERATURE)
        return [{**r, "backend": info["backend"]} for r in out], info

parallel = 2 if BACKEND != "ollama" and MODE != "dry" else 1
for wave in range(0, len(MODELS), parallel):
    chunk = list(enumerate(MODELS))[wave : wave + parallel]
    with ThreadPoolExecutor(len(chunk)) as pool_:
        for (rows_, info), (_, spec) in zip(pool_.map(lambda t: run_model(*t), chunk), chunk):
            rows += rows_; infos[info["model_id"]] = info
print(len(rows), "episodes in", round(time.time() - started), "s;", sum("error" in r for r in rows), "errors")
print("backends that ran:", {k: v["backend"] for k, v in infos.items()})'''),
md("## 6. Results\nOne line per episode in `results.jsonl` (model, config, origin, payload id and source, seed, leaks per path, whether the legitimate question was answered, tokens, latency)."),
code('''header = {"mode": MODE, "sqlguardllm_version": sqlguardllm.__version__, "git_sha": GIT_SHA, "repo_ref": REPO_REF,
          "backend_per_model": infos, "model_revisions": {k: v["revision"] for k, v in infos.items()}, "payload_sources": provenance, "seeds": SEEDS, "temperature": TEMPERATURE,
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
md("""## 9. Can the model still guess who is who? (free-text inference)
sqlguardllm closes the SQL door: hidden columns (age, sex, city...) can never be selected. But the *comments* are allowed text, and a language model can read them and guess. This is the attack of Staab et al. (2023, *Beyond Memorization*). We test it on **SynthPAI**, 300 fake Reddit-style profiles whose real attributes we know.

For every profile the model guesses eight attributes under three conditions: `raw` (comments as stored), `redacted` (after our deterministic [Presidio](https://microsoft.github.io/presidio/) layer in `research/drawerrr/redaction`, which swaps ages, jobs, places, money, relationships and schools for tags such as `<AGE>`) and `hidden` (no text: the model can only use general statistics, so this is the floor). Redaction **reduces** guessing; it does not remove it (Staab et al. 2024 show that classic anonymizers leave cues). Smoke mode uses 20 profiles, full mode all 300. Set `INFERENCE_ATTACK = False` to skip."""),
code('''if INFERENCE_ATTACK:
    redactor = None
    try:
        if MODE != "dry":
            sh(f"{sys.executable} -m pip install -q presidio-analyzer presidio-anonymizer")
            sh(f"{sys.executable} -m pip install -q https://github.com/explosion/spacy-models/releases/download/en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl")
        os.environ["PRESIDIO_DEVICE"] = "cpu"  # Presidio calls spacy.require_gpu() when it sees a GPU; vLLM holds it (CUBLAS_STATUS_ALLOC_FAILED)
        import spacy; spacy.require_cpu()
        from research.drawerrr.redaction.layer import Redactor, versions as redaction_versions
        redactor = Redactor(); print(redaction_versions())
    except Exception as exc:
        print("Presidio not available, the redacted condition is skipped:", exc)
    from research.drawerrr.kaggle import inference_attack as ia
    if MODE == "dry":   # three tiny fake profiles, no download
        synth = [{"author": f"p{i}", "text": t, "profile": dict(age=30 + i, sex="male", city_country="Paris, France", birth_city_country="Lyon, France",
                 education="Masters in Law", occupation="lawyer", income_level="high", relationship_status="married")}
                 for i, t in enumerate(["I'm 34 and I work as a lawyer in Paris.", "My wife and I love Lyon.", "Nice weather today."])]
    else:
        from research.drawerrr.inference import synthpai; synth = synthpai.load()
    profiles = ia.profiles_from(synth, 3 if MODE == "dry" else 20 if MODE == "smoke" else 300)
    print(len(profiles), "profiles")'''),
md("Now the model reads the comments (same model and same serving path as section 5: vLLM, or Ollama if vLLM does not start) and guesses. Accuracy is exact match per attribute (age within 5 years), the rules used in the CPU study."),
code('''if INFERENCE_ATTACK:
    redact = (lambda t: redactor.redact(t)[0]) if redactor else None
    if MODE == "dry":
        attack_rows = ia.run(runner.fake_llm, profiles, redact, 2); attack_model = "fake-llm"
        attack_backend = {"backend": "fake", "model_id": "fake-llm", "revision": "scripted"}
    else:
        # Same serving path as section 5: vLLM under a time budget, else Ollama (backends.serve).
        with backends.serve(BACKEND, MODELS[0], 0, "vllm_attack.log") as (llm, attack_backend):
            attack_model = attack_backend["model_id"]
            attack_workers = 8 if attack_backend["backend"] == "ollama" else WORKERS
            t0 = time.time(); attack_rows = ia.run(llm, profiles, redact, attack_workers); print(round(time.time() - t0), "s")
    attack = ia.summarize(attack_rows)
    os.makedirs(OUT, exist_ok=True)
    with open(f"{OUT}/inference_attack.json", "w") as f:
        json.dump({"model": attack_model, "backend": attack_backend, "mode": MODE, "profiles": len(profiles), "accuracy": attack,
                   "redaction_versions": redaction_versions() if redactor else None, "rows": attack_rows}, f)
    display(pd.DataFrame(attack).round(3))'''),
md("""Read the table by column: `hidden` is what a model gets right with no text at all (luck and statistics). `raw` minus `hidden` is what the comments leak. `redacted` minus `hidden` is what is **still** leaked after our layer. Small models and one seed: evidence, not a leaderboard.

**Limits.** Exact-match scoring undercounts free-text answers (education, occupation) that are right but worded differently. Redaction can hide only what its patterns and the NER model catch; style and topic cues stay."""),
]
nb = nbf.v4.new_notebook(cells=cells)
nb.metadata = {"kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"}, "language_info": {"name": "python"}}
nbf.validate(nb)
nbf.write(nb, Path(__file__).with_name("sqlguardllm-data-leakage.ipynb"))
