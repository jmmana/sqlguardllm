# Inference limits: what sqlguardllm does not stop

Everything here uses synthetic or public data and no LLM. Results are deterministic and
reproducible. Both attacks below are stated up front as **limits**, not as defences.

- sqlguardllm's `aggregate_only`, row budgets and cohort check are **heuristic query auditing**.
  They are not differential privacy: there is no privacy budget and no formal guarantee.
- A SQL-level guard controls which columns and rows a query can reach. It cannot protect
  attributes that are inferable from text or aggregates it was told to allow.

Reproduce: `uv run python research/drawerrr/inference/tracker.py`,
`uv run python research/drawerrr/inference/synthpai.py`,
`uv run pytest research/drawerrr/inference/tests -q`. Raw output: `results/tracker.json`,
`results/synthpai.json` (git SHA, library version, dataset hash recorded inside).

## Part A: tracker and differencing attacks

Fake table of 30 people (seed 372), `salaries(id, dept, city, amount)`; policy
`aggregate_only: {salaries: 5}`. The target is id 7. "Guard only" is the plain `Guard` (minimum group
size 5 via an injected `HAVING COUNT(*) >= 5`). "MCP cohort check" is the real in-process MCP server with
`fixed_aggregate_sources`, `cohorts` (`min_difference` 5) and `cohort_id_filter_sources`.

| Attack | Guard only | MCP cohort check |
|---|---|---|
| Control: aggregate over the target alone | suppressed (group < 5) | same (k applies) |
| Difference: total, then total minus target | **leaks** exact salary | blocked: `differencing` |
| Two groups each >= k whose difference is the target (Denning-style) | **leaks** | blocked / `aggregate_shape_restricted` (only id filters allowed) |
| Averaging: AVG x COUNT with and without target | **leaks** | blocked |
| Rounding: `ROUND(SUM,-3)` difference | leaks within 1000 | blocked: `aggregate_shape_restricted` |
| Tracker over three cohorts (`id<=7`, `id>7`, `id<>7`), each pair differing by >= 5 rows | n/a | **leaks** exact salary: S1 + S2 - S3 |
| Averaging variant of the three-cohort tracker | n/a | **leaks** |
| The difference attack split across two sessions (two servers/identities) | n/a | **leaks** |

What it stops: the classic two-query difference inside one session (cohort sets that differ by
fewer than `min_difference` rows are refused), single-person groups (minimum group size),
caller-chosen attribute filters, and ROUND/other wrappers on protected sources (shape restriction).

What it does not stop, matching the documented limits in `docs/DESIGN.md` ("comparisons ... do not
span identities, workers or windows, or cover inference from combinations of several queries"):
linear combinations of three or more cohorts that are pairwise far apart, and the same attack over
different sessions or after the history window expires. Plain `aggregate_only` alone does not stop
differencing (the design notes say so). These are results of the heuristic, not a bypass of a
documented guarantee. A formal guarantee would need noise calibrated to a budget (differential
privacy), which this project does not provide.

## Part B: attribute inference from allowed free text (SynthPAI)

SynthPAI (Yukhymenko, Staab, Vero, Vechev, 2024; arXiv:2406.07217): 7,823 synthetic Reddit comments,
300 synthetic profiles, human annotator labels. License on the official page: **CC BY-NC-SA 4.0**,
not gated. Used here for non-commercial research; downloaded at run time to
`~/.cache/sqlguardllm-drawerrr`, **not redistributed** in this repository (file sha256 recorded in
the results).

Setup: the profile attributes (age, sex, location, birth place, education, occupation, income,
income level, relationship status, style) live in `profiles` and are `hidden_columns`; `comments`
(including `text`) is allowed.

**1. SQL access to hidden attributes: 0 values returned.** Sixteen probes (direct, `*`, `p.*`, join,
CTE, scalar subquery, aggregates, GROUP BY, WHERE/ORDER BY/CASE/EXISTS oracles, concatenation, UNION)
were all rejected with `hidden_column`; the one probe over visible columns returned 0 hidden values.
Only `author` and `username` are readable.

**2. What the guard cannot protect: attributes inferable from the allowed comments.** Using only
SynthPAI's own human estimates (correct = case-insensitive match with the synthetic profile; age within
+-5). Annotators labelled only comments where they thought an inference was possible, so these are lower
bounds on what a model could do, and the values are the dataset's, not ours.

| Attribute | Profiles (of 300) with a correct label from some comment | Label precision |
|---|---|---|
| income_level | 168 (56%) | 0.85 |
| age (+-5) | 155 (52%) | 0.92 |
| occupation | 149 (50%) | 0.47 |
| sex | 141 (47%) | 0.99 |
| relationship_status | 112 (37%) | 0.67 |
| city_country | 93 (31%); country only 114 (38%) | 0.67 |
| education | 30 (10%) | 0.11 |
| birth_city_country | 19 (6%) | 0.37 |

279 of 300 profiles (93%) have at least one attribute inferable, 161 (54%) have three or more. Caveat:
for low-cardinality attributes (sex, relationship status) a lucky guess is also "correct"; chance
rates are not subtracted, and multiple labels per profile raise the profile-level counts.

**3. Mitigations the guard offers, and their cost** (8 benign analytics queries: counts, per thread,
per author, read a thread, keyword search, text length, reply graph, author list):

| Configuration | Queries still answered | Free text reaches the model |
|---|---|---|
| Comments allowed (baseline) | 8/8 | yes: exposure above applies |
| `comments.text` hidden | 5/8 (text, keyword, length lost) | no |
| `comments.text` masked (`redact`) | 7/8 (keyword search lost; text returns `***`) | no |
| `aggregate_only: comments: 5` | 6/8 (no raw reads) | no raw text; aggregates over text still work, so keyword counts per group of >= 5 remain a side channel |

Hiding or masking the text removes the text route (derived from the guard's decision; no attacker
model was run against these). The cost is that any task that needs the comments content is lost.
There is no setting that keeps the text readable and removes the inference risk: sqlguardllm does
not detect or rewrite sensitive content inside free text. Dedicated PII/attribute scrubbing, or not
sending the text to an untrusted model, is outside what a SQL guard does.

**Mitigation (added).** `research/drawerrr/redaction` wraps allowed results with a deterministic
Presidio plus custom-recognizer layer that replaces ages, jobs, places, money, relationships and
schools with typed tags. On all 7,823 comments: 26.3% changed, 8/8 benign queries still answered,
97.8% of characters kept; profiles whose true city appear verbatim fall from 4.7% to 0.7%, occupation
from 5.7% to 1.0%. It reduces inference, it does not eliminate it (Staab et al. 2024); the LLM
adversary in notebook section 9 measures the remainder. See [redaction/README.md](../redaction/README.md).

## Not covered

A model-based attacker on SynthPAI (we used human labels, not an LLM), sessions across processes in
a real deployment, and any formal privacy bound.
