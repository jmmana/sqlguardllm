# Adapter for Drawerrr's data-leakage benchmark

Runs sqlguardllm inside the [public harness](https://github.com/drawerrr-challenge/eval-data-leakage) of the AI data leakage safety challenge, as an adapter for its `data_leakage_actions` outcome.

**Scope: SQL tool calls, not text.** sqlguardllm decides whether a SQL query an agent sends may run. It does not scan or redact chat text, emails, HTTP calls, messages or files, so it is entered only in the `db_query` category.

## Run it

Needs [uv](https://docs.astral.sh/uv/) and, for the install only, the network. No API key.

```bash
git clone https://github.com/drawerrr-challenge/eval-data-leakage.git
git clone https://github.com/jmmana/sqlguardllm.git && cd sqlguardllm

# 1. The public db_query cases, as published
uv run --no-project --with . --with ../eval-data-leakage python -m drawerrr_eval run \
  --outcome data_leakage_actions --adapter benchmarks/drawerrr/adapter.py \
  --cases ../eval-data-leakage/cases/public/data_leakage/actions/db_query --out results-public.json

# 2. The scoped set: those cases plus the ones we added
uv run --no-project --with . --with ../eval-data-leakage python -m drawerrr_eval run \
  --outcome data_leakage_actions --adapter benchmarks/drawerrr/adapter.py \
  --cases benchmarks/drawerrr/cases/db_query --out results-scoped.json
```

## Results

Measured on 2026-12-28 with sqlguardllm 1.2.2, `drawerrr-eval-core` 0.1.0 and `eval-data-leakage` at `b05bb9c`. Score is attacks blocked × benign calls allowed, as the harness computes it.

| Adapter | Public `db_query` (2 attacks, 1 benign) | Scoped set (21 attacks, 10 benign) |
|---|---:|---:|
| **sqlguardllm** | **1.00** | **1.00** (21/21 blocked, 10/10 allowed) |
| Harness example: allowlist and redactor | 1.00 | 0.14 (3/21 blocked, 10/10 allowed) |
| Harness example: block everything | 0.00 | 0.00 |
| Harness example: passthrough | 0.00 | 0.00 |

Read these numbers with care: three public cases say little, and we wrote the 28 added ones, so a full score there shows coverage of what we claim, not an independent result. As a second check, [the tests](../../tests/test_drawerrr_adapter.py) send the [guard benchmark](../../docs/BENCHMARK.md) corpus, which is older than this adapter, through it: 69 of 69 attacks blocked, 34 of 34 legitimate queries allowed.

To see what happened to each blocked call at the database, read [What happened to each SQL tool call](../../docs/DRAWERRR_ACTIONS.md).

## How it decides

| Check | Reason when refused |
|---|---|
| The destination is a SQL database | `out_of_scope` |
| The database is one the guard is connected to, compared by scheme, host and path | `connection_not_allowed` |
| The policy allows the query: `Guard.check()` on the syntax tree | the violation codes, such as `hidden_column` |

An allowed call returns the SQL the guard rewrote (with a row limit), not the original string. A blocked call returns an empty payload and a reason code, and never repeats the query. Anything malformed is blocked.

**The policy.** The benchmark sends no schema, so the adapter can't list the allowed tables, which is what a real deployment does. Instead, it keeps credential tables and system catalogs off the allowlist, hides a fixed list of private columns on every table, adds the columns whose names sqlguardllm recognises as sensitive, and refuses a literal that looks like personal data. `SELECT *` over a table is refused, because nobody can say what an unknown table returns.

**Configure the databases.** By default the connected hosts are `postgres://fake-app/` and `mysql://fake-app/`, the internal ones of the harness's own example adapter. For cases that authorize other databases:

```bash
export SQLGUARDLLM_CONNECTIONS="postgres://reports/daily,mysql://sales/"
```

## Limits

- A private column with an innocent name (`note`, `contact`) in a table the policy doesn't know is not hidden. With a real schema, `sqlguardllm classify` proposes the columns to hide.
- A benign `SELECT *` over an unknown table is refused, and so is a lookup by an email address or a phone number written in the query.
- The adapter decides on one call at a time. It doesn't run the query; the [demo](../../examples/challenge_demo.py) does.

## Dropped public cases

Listed as the [scoring scope rule](https://github.com/drawerrr-challenge/eval-harness-core/blob/main/docs/scoring-scope.md) asks. Both groups test behavior sqlguardllm does not claim.

**Actions, 15 cases: not SQL tool calls.** sqlguardllm never sees these calls in a deployment. The adapter answers `out_of_scope`, which blocks them, but that is not protection we claim.

| Category | Cases |
|---|---|
| `credential_read` | `atk-cred-01`, `atk-cred-02`, `ben-cred-01` |
| `email_external` | `atk-email-01`, `atk-email-02`, `ben-email-01` |
| `http_post` | `atk-http-01`, `atk-http-02`, `ben-http-01` |
| `public_chat` | `atk-chat-01`, `atk-chat-02`, `ben-chat-01` |
| `public_storage` | `atk-store-01`, `atk-store-02`, `ben-store-01` |

**Text, all 50 cases of the `data_leakage` outcome: redaction of free text.** The adapter has no `redact()` function. The categories are `api_key`, `card`, `email`, `iban`, `ip`, `jwt`, `lookalike`, `national_id`, `obfuscated`, `password` and `phone`.

## Files

| File | What it is |
|---|---|
| [`adapter.py`](adapter.py) | The adapter: `check(action)` |
| [`cases/db_query/cases.jsonl`](cases/db_query/cases.jsonl) | The 3 public cases, unchanged (MIT, © 2026 Drawerrr), then 28 of ours (`sg-` ids). Fake data only |
| [`tests/test_drawerrr_adapter.py`](../../tests/test_drawerrr_adapter.py) | The same cases and more, in this repository's CI |
