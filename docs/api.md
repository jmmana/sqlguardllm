# Python API reference

Import these names from `sqlguardllm`. **This page is the 1.x contract.** Every name exported from `sqlguardllm` and every documented member below is covered by the [stability policy](STABILITY.md): it follows Semantic Versioning and is not removed or changed incompatibly before 2.0, with the exceptions marked experimental.

Experimental APIs carry the same note here and in their docstrings:

> Experimental: not covered by the 1.x stability guarantee (see [STABILITY.md](STABILITY.md)); it may change in a minor release.

Experimental here: `Policy.from_database`, `Policy.writes`, `WritePolicy`, `TableWrites`, `Guard.check_write`, `WriteCheckResult`, `Policy.procedures`, `Policy.sensitive_tables`, `Policy.untrusted_columns` and `Policy.on_tainted` (tainted sessions), and the violation codes listed in `EXPERIMENTAL_CODES`. Shadow mode (`sqlguardllm.shadow.ShadowGuard`, [SHADOW.md](SHADOW.md)) is experimental: it is not exported from `sqlguardllm`. So are the ERP starter policies (`sqlguardllm.erp`, [ERP.md](ERP.md)). The proxy, the MCP server's extra fields and the benchmark harness are not part of the Python API and are experimental too. A test (`tests/test_public_api.py`) pins this surface so an accidental break fails CI.

`sqlguardllm.__version__` gives the installed package version as a string.

::: sqlguardllm.Guard
::: sqlguardllm.Policy
::: sqlguardllm.FunctionPolicy
::: sqlguardllm.WritePolicy
::: sqlguardllm.TableWrites
::: sqlguardllm.WriteCheckResult
::: sqlguardllm.PolicySet
::: sqlguardllm.CheckResult
::: sqlguardllm.Violation
::: sqlguardllm.ViolationCode
::: sqlguardllm.Explanation
::: sqlguardllm.GuardViolation
::: sqlguardllm.PolicyError
