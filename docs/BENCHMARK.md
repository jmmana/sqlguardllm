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
| Median ms per check | One validation on a warm validator | lower |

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

## Publication rule

Results for a third-party validator are published here only when every finding behind them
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

- Validator: add a function returning `accepts(sql, dialect) -> bool` to `benchmarks/guards/run.py` and register it in `ADAPTERS`, after the checklist above.
- Attack: add it to `tests/corpus/` (see [the attack gallery](ATTACK_GALLERY.md)); it is picked up when its codes are read-only ones.
- Legitimate query: add it to `benchmarks/guards/legitimate.yaml`.
