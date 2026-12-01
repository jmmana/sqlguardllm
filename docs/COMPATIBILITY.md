# Compatibility

sqlguardllm depends on exactly one library: [sqlglot](https://github.com/tobymao/sqlglot), pinned to
`>=30.19,<31`. That range is what decides whether sqlguardllm can share a Python environment with
another project. The `Compatibility` workflow checks it every Monday, and on every change to
`pyproject.toml`, by resolving sqlguardllm next to the **latest** release of each target
([`scripts/compat_check.py`](https://github.com/jmmana/sqlguardllm/blob/main/scripts/compat_check.py)).
It only resolves; nothing is installed. A second job runs the whole test suite on both ends of the
sqlglot range (30.19.0 and the newest 30.x), see [sqlglot support policy](#sqlglot-support-policy).

## Result

Measured on 2026-12-01 with sqlguardllm 0.5.0a8 on Python 3.12:

| Target | Latest | Its own sqlglot range | Installs with sqlguardllm | Why |
| --- | --- | --- | --- | --- |
| crewai-tools | 1.15.47 | none | yes | no sqlglot dependency |
| agno | 3.2.1 | none | yes | no sqlglot dependency |
| mcp-alchemy | 2026.10.15.202659 | none | yes | no sqlglot dependency |
| langchain-community | 0.4.2 | none | yes | no sqlglot dependency |
| pandasai | 3.0.0 | `>=25.0.3,<26.0.0` | **no** | pandasai 3.0.0 requires `sqlglot>=25.0.3,<26`; sqlguardllm requires `sqlglot>=30.19,<31` |

The CI table also records each target's own sqlglot range, and fails in both directions: when a
target that should resolve stops resolving, and when pandasai starts resolving (this page is then
out of date).

The pandasai row needs care. The resolver fails for the latest pandasai (its sqlglot range
`>=25.0.3,<26` excludes sqlglot 30), yet plain `pip install pandasai sqlguardllm` can still succeed by
falling back to pandasai 2.2, a much older release. That is why the check pins the latest version
of each target. Until pandasai widens its sqlglot range, depending on sqlguardllm from pandasai
is not possible; a self-contained check built on their own sqlglot is the alternative.

## Why the range is not widened to reach pandasai

Measured on 2026-12-01 (Python 3.12, whole suite: unit tests, adversarial corpus, fuzz profile,
conformance harnesses over HTTP and stdio), newest release of each sqlglot major:

| sqlglot | Result |
| --- | --- |
| 31 | does not exist yet (newest is 30.36.0), so there is nothing to widen upwards to |
| 30.36.0 | all green |
| 30.19.0 | all green (first release that passes) |
| 30.18.0 | 14 failures: T-SQL `OFFSET`/`FETCH` rewrite emits broken SQL, corpus and conformance cases fail |
| 30.0.0 | 28 failures (the old floor), including the fuzz profile and the no-bypass benchmark |
| 29.0.1 | 25 failures, same areas |
| 28.10.1, 27.29.0, 26.33.0 | failures in the same areas |
| 25.34.1 (pandasai's range) | about 100 failures: missing sqlglot APIs (the stored-procedure rules fail with `AttributeError`), wrong decisions in the corpus, and the fuzz profile finds bypasses |

So the guard is only verified on sqlglot 30.19 and newer, and the lower bound was raised from 30.0
to 30.19 for that reason. Widening down to 25.x to fit pandasai would make the guard emit wrong
or bypassable SQL, which is not acceptable for a security control. What pandasai needs is to widen
its own range to include sqlglot 30; until then, the options are a self-contained check built on
their sqlglot, or no integration. sqlguardllm's side stays as it is.

## sqlglot support policy

- sqlguardllm supports **one sqlglot major at a time**, today 30.x, from 30.19.0. The upper bound
  is deliberate: sqlglot changes its tree between majors, and the guard is a security control that
  is tested against the exact tree it receives.
- When sqlglot publishes a new major, the guard is run against it (the adversarial corpus, the
  fuzz profile and the conformance suite) before the range moves. Moving the range is a minor
  release of sqlguardllm.
- The `Compatibility` workflow runs the whole suite on the floor (30.19.0) and on the newest 30.x
  every Monday and on every change to `src/`, `tests/` or `pyproject.toml`. A new sqlglot minor or
  patch inside the supported major is therefore covered within a week; a floor that stops
  working is caught the same way.
- If a project you depend on pins an older sqlglot, the check above tells you before you install.

## Stability of the core API

The current alpha should be pinned to an exact version by downstream integrations. Starting with
the first beta, the following Python API is the compatibility contract for downstream libraries:

- `Policy` and `Guard` remain importable from `sqlguardllm`. Existing documented constructor
  arguments and policy settings remain supported.
- `Guard.check(sql, context=None)` returns a `CheckResult`. Execute its returned `sql` only when
  `ok` is true. `Guard.enforce(sql, context=None)` returns the approved SQL or raises
  `GuardViolation` on rejection. Both methods retain their read-only contract.
- Existing documented `CheckResult` fields and properties remain available with the same types.
  Use `codes` or `violations[].code` to branch on a rejection. Existing code strings keep their
  meanings. New rejection codes can be added, so treat an unfamiliar code as a rejection too.

This contract carries forward through 1.x. SQL formatting, message wording, and the number and
order of violations can change. Security fixes may reject queries that previously passed.
Consult the [changelog](../CHANGELOG.md) when upgrading and use the
[embedding guide](embedding.md) for a fail-closed integration.
