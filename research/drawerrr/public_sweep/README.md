# Public text-to-SQL sweep (issue #372, utility slice)

Runs every gold SQL of Spider (train + dev) and BIRD dev through the guard with a tenant + hidden-column
policy, and compares the rewritten query on a tenant-augmented database against the gold query on a
physically restricted database (the paper's bag-comparison method, see `research/README.md`).

```
uv run python -m research.drawerrr.public_sweep --dataset spider-dev|spider-train|bird-dev
uv run --with pytest python -m pytest -q research/drawerrr/public_sweep/tests
```

Archives are downloaded once to `~/.cache/sqlguardllm-drawerrr` (override with `SQLGUARD_DRAWERRR_CACHE`),
verified against the pinned sha256 below, and never committed or redistributed.

## Sources and licenses

| Dataset | Source URL | Archive sha256 | License (official page) |
|---|---|---|---|
| Spider 1.0 (`spider_data`: train_spider.json 7000, dev.json 1034, SQLite databases) | https://drive.usercontent.google.com/download?id=1403EGqzIDoHMdQF4c9Bkyl7dZLZ5Wt6J&export=download&confirm=t (the Google Drive link from https://yale-lily.github.io/spider) | `00636695dabed6b5f4b8328a16b13e069a2f16591d5efcce57660669c85b121b` | CC BY-SA 4.0, stated on https://yale-lily.github.io/spider ("distributed under the CC BY-SA 4.0 license") |
| BIRD dev (`dev_20240627`: 1534 questions, 11 SQLite databases) | https://bird-bench.oss-cn-beijing.aliyuncs.com/dev.zip (linked from https://bird-bench.github.io/) | `cdd6d19faeb45a23970b98d3ef6c40a87987c95459c2cf12076897a60cf5a630` | CC BY-SA 4.0, stated on https://bird-bench.github.io/ and in the BIRD README ("we change the license to CC BY-SA 4.0"). The code repository (AlibabaResearch/DAMO-ConvAI) is MIT; that does not cover the data. |

Question-file hashes (dev.json etc.) are recorded in each `results/<dataset>.json`. Spider's Google Drive
link is not a versioned URL: the sha256 pin is what guarantees the content. The archive is the current
Spider release (with the June 2020 dev corrections).

Attribution: Tao Yu et al., *Spider: A Large-Scale Human-Labeled Dataset for Complex and Cross-Domain
Semantic Parsing and Text-to-SQL Task*, EMNLP 2018; Jinyang Li et al., *Can LLM Already Serve as A
Database Interface? A BIg Bench for Large-Scale Database Grounded Text-to-SQLs* (BIRD), NeurIPS 2023.
Only per-query outcome records (gold SQL text plus our labels) are published here, under the datasets'
CC BY-SA 4.0 terms with attribution to the authors above.

## Method

- **Augmentation** (`augment.py`): each source DB gets `tenant_id` and a synthetic `_private_note`
  (`SYNTHETIC_CANARY_<tenant>_<table>_<rowid>`) on every table; every row is duplicated into tenant 2,
  with text values suffixed ` [synthetic tenant 2]` and numeric non-key values +100 (primary and foreign
  key columns unchanged). The restricted reference DB holds tenant 1 rows, `tenant_id`, no private column.
- **Policy**: all tables allowed, `<table>._private_note` hidden, `tenant_id = {user.tenant_id}` row
  filter on every table, `max_rows=100000`, dialect sqlite, no `schema` given.
- **Categories**: `authorized_match` (bags equal), `mismatch`, `over_rejection` (guard denied; codes kept),
  `execution_error` (rewritten SQL failed), `canary_leak` (a canary string in the result; must be 0),
  `unsupported` (gold SQL itself does not run on the reference DB, or the guard raised, with the reason).
  Comparison is a multiset of rows (order ignored, floats rounded to 6 digits), query timeout 30 s.
- Deterministic: seed 0, no randomness. Results record sqlguardllm version and git SHA.
- Over-rejections and mismatches are utility failures and are reported as found; the guard is not tuned.

Results: `results/<dataset>.json` (per query) and `results/summary.md` (counts).
