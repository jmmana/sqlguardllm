# MCP distribution

Parent: #132. Registry identity: `io.github.jmmana/sqlguardllm`.

## Release gates

1. Validate server.json against its declared official schema in CI.
2. Synchronize the manifest package version and runtime extra pin with pyproject.toml.
3. Publish a new PyPI release containing the mcp-name ownership marker in its description using the existing trusted publishing workflow.
4. Verify the exact published version and install its MCP extra in a clean environment:
   `uvx --from "sqlguardllm[mcp]==VERSION" sqlguardllm mcp --help`.
5. Verify stdio initialization and tools against the synthetic SQLite demo, including denial of writes and hidden columns.
6. Authenticate the official MCP publisher with GitHub and publish the manifest. Verify the public registry entry before closing #135. Never commit credentials.

Use a trusted local policy, context supplied by the operator, and a read-only database account. See [MCP setup](MCP.md) and [threat model](THREAT_MODEL.md). Alpha software; not a replacement for database authorization.

## Distribution tracker

The [distribution epic](https://github.com/jmmana/sqlguardllm/issues/132) tracks current status and evidence. Listing status below was verified on November 29, 2026 (Bogotá).

| Channel | Issue | Status | Evidence |
| --- | --- | --- | --- |
| Official MCP Registry | [#135](https://github.com/jmmana/sqlguardllm/issues/135) | Awaiting a release with the PyPI ownership marker | [Public registry lookup](https://registry.modelcontextprotocol.io/v0.1/servers?search=io.github.jmmana%2Fsqlguardllm) |
| Awesome MCP Servers | [#137](https://github.com/jmmana/sqlguardllm/issues/137) | Submitted for review | [Open PR #21180](https://github.com/punkpeye/awesome-mcp-servers/pull/21180) |
| Glama | [#138](https://github.com/jmmana/sqlguardllm/issues/138) | Published with a public badge; tool inspection pending | [Listing](https://glama.ai/mcp/servers/jmmana/sqlguardllm) and [schema](https://glama.ai/mcp/servers/jmmana/sqlguardllm/schema) |
| MCP.so | [#139](https://github.com/jmmana/sqlguardllm/issues/139) | Paid submission shown in the live form | [Submission form](https://mcp.so/submit) |
| Smithery | [#140](https://github.com/jmmana/sqlguardllm/issues/140) | Local stdio submission route unverified | [Platform announcement](https://smithery.ai/future) |
| PulseMCP | [#141](https://github.com/jmmana/sqlguardllm/issues/141) | Submissions paused | [Directory](https://www.pulsemcp.com/servers) |
| Additional directories | [#142](https://github.com/jmmana/sqlguardllm/issues/142) | Existing listing verified | [nl2sql.ai](https://nl2sql.ai/tools/sqlguardllm) |
| M8ven | [#143](https://github.com/jmmana/sqlguardllm/issues/143) | Ownership claim unverified | [Account access details](https://m8ven.ai/pricing) |
| OWASP GenAI Crosswalk | [#144](https://github.com/jmmana/sqlguardllm/issues/144) | Submitted for review | [Open PR #447](https://github.com/GenAI-Security-Project/crosswalk/pull/447) |

Check existing listings and current contribution rules before submitting. Record the submission and acceptance separately in the corresponding issue.

## Published package verification

Run the CLI check before configuring a client:

```sh
uvx --from "sqlguardllm[mcp]==0.5.0a7" sqlguardllm mcp --help
```

Use the [synthetic SQLite demo](MCP.md#2-try-it-with-the-demo-database) to initialize a client over stdio. Pin the package as above and supply the manager role and trusted branch context from the example. A successful check discovers four tools, counts three allowed invoices and denies the example hidden-column read and write. These checks passed against the PyPI artifact on Linux. The [installation matrix](https://github.com/jmmana/sqlguardllm/actions/runs/46308681155) tested source installations on Linux, macOS and Windows. Track published-artifact checks on macOS and Windows in [#148](https://github.com/jmmana/sqlguardllm/issues/148).

To run the published-package smoke test on all three operating systems, dispatch
[MCP registry checks](https://github.com/jmmana/sqlguardllm/actions/workflows/mcp-registry-check.yml)
from `main` with the exact PyPI version in `published_version`. To reproduce one
matrix leg locally from this repository, run:

```sh
uv run --no-project --with "sqlguardllm[mcp]==0.5.0a7" python scripts/verify-published-mcp.py 0.5.0a7
```

## Automation

Extend the existing tag-triggered release workflow only after the registry authentication method and publisher version are verified. The registry publication job must depend on successful PyPI publication and smoke tests, use scoped OIDC permissions where supported, and be safe to retry. Never publish from untrusted pull requests.
