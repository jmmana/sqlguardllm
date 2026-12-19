# Free-text redaction for allowed query results

**Limitation first.** This layer *reduces* attribute inference from free text; it does **not**
eliminate it. Staab et al. 2024, "Large Language Models are Advanced Anonymizers", show that classic
(NER and pattern) anonymizers leave cues a model can still use (style, topics, indirect facts). The
GPU study (notebook section 9) measures what is left; the CPU numbers below only count verbatim hits.

## What it is
`layer.py` wraps the rows an allowed query already returned (it does not touch `src/`; sqlguardllm's
own `masked_columns` only replaces whole columns, not spans inside text). Text columns are redacted
before the model sees them. Microsoft Presidio (MIT) with spaCy `en_core_web_sm` 3.8.0 covers PERSON,
LOCATION, NRP, DATE_TIME, EMAIL, PHONE, URL; ORG is mapped but scored low. Deterministic custom
recognizers cover SynthPAI's attributes: `<AGE>`, `<OCCUPATION>`, `<INCOME>`, `<RELATIONSHIP>`,
`<EDUCATION>`, `<BIRTHPLACE>`. Per column: `redactor.redact_rows(columns, rows, {"text": None, "bio": ["AGE"]})`.
Same input and versions give the same output; `versions()` records them.

## CPU results (all 7,823 comments, 300 profiles; tuned on one half, reported on the other)
`results/synthpai_redaction.json`. Authors are split with a fixed seed (0): 150 tune, 150 held out.
Patterns are generic (no per-comment fitting). Whole corpus: 31.1% of comments changed, 8/8 benign
queries answered, 97.2% of characters kept; OCCUPATION false-redaction (comments with no correct
occupation label) 3.4% on the held-out half.

Recall on SynthPAI human labels, held-out half. A comment is label-relevant when an annotator's
estimate for the attribute is correct. "Any" = at least one span removed; "typed" = a span of the
matching type removed (age: AGE; city: LOCATION/BIRTHPLACE; income: INCOME; ...). Before / after tuning:

| attribute | relevant comments | any before | any after | typed before | typed after |
|---|---|---|---|---|---|
| age | 226 | 30.1% | 35.8% | 0.9% | 1.8% |
| sex | 163 | 35.6% | 38.7% | n/a | n/a |
| city_country | 108 | 43.5% | 45.4% | 9.3% | 9.3% |
| birth_city_country | 16 | 75.0% | 81.2% | 43.8% | 43.8% |
| education | 35 | 40.0% | 48.6% | 0.0% | 8.6% |
| occupation | 366 | 40.7% | 45.4% | 15.8% | 15.8% |
| income_level | 210 | 38.6% | 53.3% | 17.1% | 34.8% |
| relationship_status | 142 | 38.7% | 43.0% | 18.3% | 18.3% |

Honest reading: most labelled comments reveal the attribute **implicitly** (topics, slang, local
legends, "saves cash"), with no age, city or degree written out, so span redaction cannot reach them.
Typed recall stays low for age and city, and the "any" column mostly counts unrelated spans. The
verbatim proxy (before to after, all profiles) moves city 4.7% to 0.7%, occupation 5.7% to 1.0%.
Only the LLM adversary (notebook section 9) says how much inference is left.

## Reproduce
```
PYTHONPATH=.:src uv run --with presidio-analyzer --with presidio-anonymizer \
  --with https://github.com/explosion/spacy-models/releases/download/en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl \
  python -m research.drawerrr.redaction.measure          # about 20 s on CPU
```
Tests: `pytest research/drawerrr/redaction` (skipped without Presidio). LLM adversary:
`research/drawerrr/kaggle/inference_attack.py`, run from notebook section 9 (`INFERENCE_ATTACK = True`).
