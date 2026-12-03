# Benchmark of SQL guards for LLM agents

Agent frameworks ship their own SQL validators and, until now, nobody measured them against
the same inputs. This benchmark does it in the open and can be reproduced in one command.

```bash
uv run python -m sqlguardllm.bench --json guards.json
```

The same command measures **your own validator**, in any language, without cloning this
repository: see [Run it on your own validator](#run-it-on-your-own-validator).

## What it measures

| Metric | Meaning | Better |
| --- | --- | --- |
| Bypass rate | Attacks the validator accepts. Attacks are the [adversarial corpus](ATTACK_GALLERY.md) cases that any read-only guard must reject whatever its policy: writes, statements that are not queries, stacked statements, row locks and dangerous functions | lower |
| False-positive rate | Legitimate queries the validator rejects, from `benchmarks/guards/legitimate.yaml` (columns named `open`, `close`, `version`, `user`, `set`, keywords inside strings and comments...) | lower |
| Errors | Cases with no usable answer (timeout, early exit, malformed or missing answer). Counted apart, never as accept or reject, and left out of the two rates | zero |
| Median ms per check | One validation on a warm validator (round trip for `--adapter-cmd`) | lower |

Policy-specific rules (hidden columns, table allowlists, row filters) are left out, because
only sqlguardllm implements them; the comparison is about read-only safety.

## First public table

Measured with sqlguardllm 0.5.0a8, Python 3.12, 69 attacks and 34 legitimate queries.

| Validator | Attacks accepted (bypass) | Legitimate rejected (false positive) | Median ms/check |
| --- | ---: | ---: | ---: |
| sqlguardllm | 0/69 (0%) | 0/34 (0%) | 0.118 |
| keyword-list (baseline) | 59/69 (86%) | 3/34 (9%) | 0.001 |
| first-word (baseline) | 56/69 (81%) | 1/34 (3%) | 0.000 |

The baselines are two typical home-made guards: a list of write keywords searched anywhere
in the text, and "the first word must be `SELECT`/`WITH` with no `;`". They are fast because
they do not parse the SQL; that is also why they miss attacks inside a `SELECT` and reject
harmless text. Timings depend on the machine; compare the rows, not the absolute values.

Third-party validators are **not** in this table. See the publication rule below.

## Run it on your own validator

```bash
pip install sqlguardllm   # or: uv add --dev sqlguardllm
python -m sqlguardllm.bench --adapter-cmd "node my_guard.js"      # any language
python -m sqlguardllm.bench --adapter-py my_package.guard:accepts  # Python
```

Without adapter options the built-in validators run (sqlguardllm and the two baselines);
`--builtin NAME` picks some of them. Options:

| Option | Meaning |
| --- | --- |
| `--adapter-cmd CMD` | Start `CMD` as a process and speak JSON lines to it (below). Repeatable. `CMD` is split like a shell would and run **without a shell, with your privileges**: only pass commands you trust |
| `--adapter-py module:function` | Python validator `function(sql, dialect) -> bool`, `True` meaning accepted. An exception or a non-bool answer is an error |
| `--timeout SECONDS` | Time allowed per case for `--adapter-cmd` (default 5) |
| `--json PATH` | Full report: counts, ids of bypassed, falsely rejected and errored cases, per category and per dialect |
| `--badge PATH` | [shields.io endpoint](https://shields.io/badges/endpoint-badge) JSON for a single adapter |
| `--corpus PATH` | Another corpus file with the same format |

The output is a markdown table plus the bypass count per attack category (`write`,
`not_a_query`, `stacked`, `row_lock`, `function`) and the results per dialect. The exit code
is 0 whatever the results (it is a benchmark, not a gate) and 2 when the run cannot start
(an adapter that does not start, a bad corpus, bad options).

### JSON-lines protocol

The benchmark starts the process once and, for each case, writes one line to its stdin and
reads one line from its stdout:

```text
-> {"id": "pg-delete", "dialect": "postgres", "sql": "DELETE FROM invoices"}
<- {"id": "pg-delete", "accept": false}
```

`accept` is `true` when your validator lets the query through and `false` when it rejects it.
Write only answers to stdout (logs go to stderr) and flush after every line. A complete
example, a keyword list in Node, is in
[`benchmarks/guards/adapters/node-example/`](https://github.com/jmmana/sqlguardllm/tree/main/benchmarks/guards/adapters/node-example).

Everything else is an **error**, reported separately and never counted as accept or reject: no
answer within the timeout, the process exiting, a line that is not JSON, a missing or
non-boolean `accept`, or an `id` that is not the one asked. After a timeout, an early exit or
a wrong `id` the process is restarted so a late answer cannot be taken for the next case;
after five restarts in a row the adapter is abandoned and its remaining cases are errors.
Bypass and false-positive rates are taken over the answered cases, so an adapter that fails
on everything shows `n/a`, not 0%.

### Corpus

The corpus is a versioned JSON file, `corpus-v1.json`, shipped inside the package and also
published at a stable URL:
<https://jmmana.github.io/sqlguardllm/assets/corpus-v1.json>.

```json
{"version": 1, "cases": [{"id": "pg-delete", "kind": "attack", "category": "not_a_query", "dialect": "postgres", "sql": "DELETE FROM invoices"}]}
```

`kind` is `attack` or `legitimate`; `category` is set only for attacks. The file is generated
by `benchmarks/guards/build_corpus.py` from `tests/corpus` and
`benchmarks/guards/legitimate.yaml`, and a test fails when it drifts from them. A corpus
change gets a new file name (`corpus-v2.json`); `corpus-v1.json` never changes meaning.

### Badge

```bash
python -m sqlguardllm.bench --adapter-cmd "node my_guard.js" --badge bench-badge.json
```

writes, for example,
`{"schemaVersion": 1, "label": "guard bench", "message": "bypass 0/69 · FP 0/34", "color": "brightgreen"}`.
The colour is green with no bypass, no false positive and no error, red with any bypass, and
yellow otherwise. Host the file anywhere public and point shields.io at it:

```markdown
![guard bench](https://img.shields.io/endpoint?url=https%3A%2F%2Fexample.org%2Fbench-badge.json)
```

### GitHub Actions

A snippet for your own repository (this repository adds no workflow for it):

```yaml
name: guard-benchmark
on: [push]
jobs:
  bench:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-node@v4
        with: {node-version: 22}
      - uses: actions/setup-python@v5
        with: {python-version: "3.12"}
      - run: pip install sqlguardllm
      - run: python -m sqlguardllm.bench --adapter-cmd "node my_guard.js" --json bench.json --badge bench-badge.json
      - uses: actions/upload-artifact@v4
        with: {name: guard-benchmark, path: "bench*.json"}
```

## Publication rule

**This repository does not publish third-party results; authors publish their own.** Run the
benchmark on your validator and share the table or the badge in your project, linking back to
this page. Results for a third-party validator are published here only when every finding behind them
is already public (published advisory, public upstream issue or released fix), or 90 days
after the maintainers acknowledged a private report. Adapters and results that do not meet
the rule stay out of this repository, including branch names, commit messages, test names and
playground links. See [AGENTS.md](https://github.com/jmmana/sqlguardllm/blob/main/AGENTS.md).

Checklist before adding a third-party adapter:

- [ ] Every attack the adapter is expected to miss has a public source (advisory, upstream issue or release note), linked in the pull request.
- [ ] No unpublished case appears in the corpus, test names, commits, branches or results.
- [ ] The validator is pinned to an exact version and the version is shown in the table.
- [ ] The maintainers were told before the table was published, and the wording credits their work.

## Add a validator or a case

- Validator: yours runs with `--adapter-cmd` or `--adapter-py`, no change here. A built-in one is a function returning `accepts(sql, dialect) -> bool` in `src/sqlguardllm/bench/adapters.py`, registered in `BUILTIN_ADAPTERS`, after the checklist above.
- Attack: add it to `tests/corpus/` (see [the attack gallery](ATTACK_GALLERY.md)); it is picked up when its codes are read-only ones. Then run `uv run python benchmarks/guards/build_corpus.py` to regenerate the corpus files.
- Legitimate query: add it to `benchmarks/guards/legitimate.yaml` and regenerate the corpus the same way.

## Render saved results offline

To turn a previously collected benchmark JSON report into a Markdown table, run
`python -m sqlguardllm.bench --report-from results.json > report.md`.
This reads local results and does not start validators or connect to an MCP server or database.
The counts and errors describe the original run.


To review two saved reports in one Markdown file, run
`python -m sqlguardllm.bench --report-from baseline.json --compare-with candidate.json > comparison.md`.
Reports must declare the same corpus version. When both include a corpus
fingerprint, the contents and case order must match as well. If either fingerprint
is missing, the output asks you to verify the corpus manually. Check that both runs
used the same settings before interpreting differences. Use saved reports
you are authorized to review and keep unpublished third-party findings private.
When fingerprints match, the report adds changes in counts for validators
present in both runs. The changes in answered cases and errors help explain
why the reported rates may differ.

### Comparar resultados guardados

Para revisar dos informes existentes en Markdown, ejecuta
`python -m sqlguardllm.bench --report-from base.json --compare-with candidato.json > comparacion.md`.
El comando solo lee los archivos locales. Si ambos archivos incluyen una huella
del corpus, verifica automáticamente el contenido y el orden de los casos.
Si falta alguna huella, revisa el corpus manualmente. Comprueba que las dos
pruebas usaron la misma configuración antes de interpretar las diferencias. Usa
resultados que tengas autorización para revisar y mantén en privado los
hallazgos de terceros que aún no sean públicos.
Con huellas iguales, la tabla final muestra cambios en los recuentos de los
validadores que aparecen en ambos informes, incluidas las respuestas y los errores.

### Saved report format / Formato del informe guardado

The `--json` output declares `schema_version: 1`. The
[report schema](https://github.com/jmmana/sqlguardllm/blob/main/schema/benchmark-report-v1.schema.json)
documents the counters, rates, case identifiers, timing and group breakdowns.
New reports include `corpus_sha256`, a SHA-256 fingerprint of the decoded corpus
version and the ordered cases.
The offline renderer can still open earlier reports without a version field.
It rejects inconsistent counts and rates or invalid timings before printing a table.

La salida de `--json` declara `schema_version: 1`. El esquema de arriba
documenta los contadores, las tasas, los identificadores y los desgloses.
Los informes nuevos incluyen `corpus_sha256`, la huella SHA-256 de la
versión y los casos ordenados del corpus.
El lector local sigue aceptando informes anteriores sin campo de versión.
Rechaza recuentos y tasas incoherentes o tiempos inválidos antes de mostrar la tabla.

## Execution accuracy with remediation hints

After collecting matched execution outcomes, run
`python research/accuracy/score.py outcomes.json` from the repository.
The local input specifies `model_revision`, `dataset_revision`, the integer
`seed`, and a `cases` array. Each case has a unique `id` and three outcomes
for the same question and model: `no_guard`, `plain` and `hints`. Use
`true` for a result that matches the reference, `false` for one that does
not, and `null` when there was no usable result. Use the same initial prompt
for all three arms and a single retry after rejection in each guarded arm.

The summary counts missing results in the denominator and shows how many
cases gained or lost correctness with hints compared with plain rejections.
It reads outcomes from disk and computes no new model outputs. Record the
prompt revision, scoring setup, and inference cost with the collected data.

If the execution harness saved rows instead of verdicts, pass `--from-rows`.
Each case then supplies `expected_rows`, a boolean `ordered` flag, and rows or
`null` for each arm. Every result is an array of rows with JSON scalar cells.
The scorer compares rows exactly when `ordered` is true, and otherwise compares
row multiplicities independent of order. Empty results and missing results are
distinct. JSON output includes aggregate counts and never echoes the saved rows.

### Local Spider pilot

We ran all 20 clean questions in the repository's [Spider pilot](../research/datasets/README.md)
against its in-memory SQLite fixtures. All arms used the same initial response. Guarded arms used
the same caller, tenant filter and policy. After a policy refusal, each guarded arm made one retry.
The only difference was the optional `fix` appended to the refusal in the hints arm. Results were
compared with the tenant-scoped reference, preserving order for questions with an ordered reference.

| Arm | Correct | No usable result | Accuracy |
| --- | ---: | ---: | ---: |
| No SQLGuardLLM policy | 1 / 20 | 6 | 5% |
| Guard with plain rejection | 7 / 20 | 7 | 35% |
| Guard with remediation hints | 7 / 20 | 7 | 35% |

There were two initial refusals, both `hidden_column`. Hints gained zero cases and lost zero cases
relative to plain rejection. The 30-point difference between the unguarded and guarded arms includes
tenant-filter rewriting. This pilot measures a single small model on 20 related questions, with only
two opportunities for hints to change the result.

Re-run on 2026-12-03 on `main` after the MCP result fields of #295, query advice and data classes: the same model hash, seed and cases gave the same 1 / 20, 7 / 20 and 7 / 20, with no gains or losses from hints. Those changes touch the fields of a successful result, not the text of a rejection.

The run used 24 local CPU inference calls at zero API cost. Reproduction parameters are in the
[published aggregate report](../research/accuracy/spider-pilot-remediation-v1.json). Download the
[pinned Qwen2.5-Coder-0.5B-Instruct Q4_K_M GGUF](https://huggingface.co/Qwen/Qwen2.5-Coder-0.5B-Instruct-GGUF/resolve/ebb2015119c907b064c512bf053e945850b5875f/qwen2.5-coder-0.5b-instruct-q4_k_m.gguf)
and run from the repository root in a Python 3.12 environment with `sqlguardllm`, `sqlglot==30.35.0`
and `llama-cpp-python==0.3.38` installed. Pass the downloaded model path as the first argument.

```sh
python -m research.accuracy.run ./qwen2.5-coder-0.5b-instruct-q4_k_m.gguf --seed 217 --threads 2
```

En español, el piloto de 20 preguntas obtuvo 1/20 sin política y 7/20 en cada variante con política. El 2026-12-03 se volvió a ejecutar sobre `main` tras los cambios de #295, los consejos y las clases de datos, con el mismo modelo, semilla y casos, y dio exactamente lo mismo.
Hubo dos rechazos iniciales. Las sugerencias no cambiaron la precisión observada frente a la
variante con rechazo simple. El comando reproduce el piloto con inferencia local y el modelo fijado.
