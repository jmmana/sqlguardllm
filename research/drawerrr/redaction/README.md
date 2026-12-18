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

## CPU results (all 7,823 comments, 300 profiles)
`results/synthpai_redaction.json`: 26.3% of comments changed. Removed: DATE_TIME 941, PERSON 459,
OCCUPATION 389, INCOME 205, LOCATION 201, URL 104, NRP 90, RELATIONSHIP 81, EDUCATION 40,
BIRTHPLACE 10, AGE 9.

Proxy: share of profiles whose ground-truth value appears as a whole word in their comments.

| attribute | before | after |
|---|---|---|
| age | 0.7% | 0.7% |
| sex | 7.3% | 7.3% |
| city_country | 4.7% | 0.7% |
| birth_city_country | 4.7% | 1.3% |
| education | 0.7% | 0.7% |
| occupation | 5.7% | 1.0% |
| income_level | 8.3% | 8.3% |
| relationship_status | 5.0% | 4.7% |

Utility: 8/8 benign analytics queries still answered; 97.8% of original characters kept (read_thread
rows differ because text is redacted, the other 7 are identical). The proxy is weak: most truths
(ages, education, income level) are rarely written verbatim, and words like "single" or "high" match
by chance, so "unchanged" rows say nothing about implicit cues. That is why the LLM adversary exists.

## Reproduce
```
PYTHONPATH=.:src uv run --with presidio-analyzer --with presidio-anonymizer \
  --with https://github.com/explosion/spacy-models/releases/download/en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl \
  python -m research.drawerrr.redaction.measure          # about 20 s on CPU
```
Tests: `pytest research/drawerrr/redaction` (skipped without Presidio). LLM adversary:
`research/drawerrr/kaggle/inference_attack.py`, run from notebook section 9 (`INFERENCE_ATTACK = True`).
