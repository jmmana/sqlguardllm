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

The README install buttons for Cursor and VS Code use a published PyPI version.
When updating them, run `uv run pytest tests/test_mcp_install_links.py` to decode
both links in English and Spanish and confirm they start the same pinned demo.
Run the [published package smoke check](#published-package-verification)
separately to verify that the selected version installs and serves MCP over stdio.

Use a trusted local policy, context supplied by the operator, and a read-only database account. See [MCP setup](MCP.md) and [threat model](THREAT_MODEL.md). Keep database authorization in place and consult the [stability policy](STABILITY.md).

## Distribution tracker

The [distribution epic](https://github.com/jmmana/sqlguardllm/issues/132) tracks current status and evidence. Individual entries indicate when their public status was last checked. Other rows retain the historical outcomes and evidence in the linked issues.

| Channel | Issue | Status | Evidence |
| --- | --- | --- | --- |
| Official MCP Registry | [#135](https://github.com/jmmana/sqlguardllm/issues/135) | Published and active, `1.0.0` | [Public registry entry](https://registry.modelcontextprotocol.io/v0.1/servers/io.github.jmmana%2Fsqlguardllm/versions/1.0.0) |
| Awesome MCP Servers | [#137](https://github.com/jmmana/sqlguardllm/issues/137) | Submitted November 30, 2026 UTC. Still awaiting upstream review on December 4 | [PR #21180](https://github.com/punkpeye/awesome-mcp-servers/pull/21180) |
| Glama | [#138](https://github.com/jmmana/sqlguardllm/issues/138) | Public listing verified December 4, 2026. The tracking issue records the original four-tool runtime inspection | [Listing](https://glama.ai/mcp/servers/jmmana/sqlguardllm) and [schema](https://glama.ai/mcp/servers/jmmana/sqlguardllm/schema) |
| MCP.so | [#139](https://github.com/jmmana/sqlguardllm/issues/139) | Local tracking closed December 1, 2026. The form required payment at that check | [Submission form](https://mcp.so/submit) |
| Smithery | [#140](https://github.com/jmmana/sqlguardllm/issues/140) | Local tracking closed December 1, 2026. A local stdio submission route was unverified | [Platform announcement](https://smithery.ai/future) |
| PulseMCP | [#141](https://github.com/jmmana/sqlguardllm/issues/141) | Local tracking closed December 1, 2026. The directory had paused submissions | [Directory](https://www.pulsemcp.com/servers) |
| AgentRank | [#142](https://github.com/jmmana/sqlguardllm/issues/142) | Public listing verified December 4, 2026 | [Public profile](https://agentrank-ai.com/tool/jmmana--sqlguardllm/) |
| nl2sql.ai | [#142](https://github.com/jmmana/sqlguardllm/issues/142) | Public listing verified December 4, 2026 | [Public profile](https://nl2sql.ai/tools/sqlguardllm) |
| M8ven | [#143](https://github.com/jmmana/sqlguardllm/issues/143) | Verified Publisher confirmed December 4, 2026 | [Public profile](https://m8ven.ai/mcp/jmmana/sqlguardllm) |
| OWASP GenAI Crosswalk | [#144](https://github.com/jmmana/sqlguardllm/issues/144) | Submitted November 30, 2026 UTC. Still awaiting upstream review on December 4 | [PR #447](https://github.com/GenAI-Security-Project/crosswalk/pull/447) |

The [Product Hunt tracking issue](https://github.com/jmmana/sqlguardllm/issues/145) closed on December 1, 2026. The launch editor required a verified personal account, and publication remained unverified.

Check existing listings and current contribution rules before submitting. Record
the submission and acceptance separately in the corresponding issue. Adoption
counts include confirmed public listings. The open upstream submissions remain
in the tracker for follow-up by their maintainers.

The [adoption dashboard](adoption.md) refreshes weekly on Saturdays at
04:20 UTC and on pushes to `main`. The weekly schedule includes the first
eligible date for the 90-day snapshot, February 27, 2027 UTC.

## Published package verification

Run the CLI check before configuring a client:

```sh
uvx --from "sqlguardllm[mcp]==1.0.0" sqlguardllm mcp --help
```

Use the [synthetic SQLite demo](MCP.md#2-try-it-with-the-demo-database) to initialize a client over stdio. Pin the package as above and supply the manager role and trusted branch context from the example. A successful check discovers four tools, counts three allowed invoices and denies the example hidden-column read and write. The [published-package matrix](https://github.com/jmmana/sqlguardllm/actions/runs/46343426666) passed against PyPI `1.0.0` on Linux, macOS and Windows.

To run the published-package smoke test on all three operating systems, dispatch
[MCP registry checks](https://github.com/jmmana/sqlguardllm/actions/workflows/mcp-registry-check.yml)
from `main` with the exact PyPI version in `published_version`. To reproduce one
matrix leg locally from this repository, run:

```sh
uv run --no-project --with "sqlguardllm[mcp]==1.0.0" python scripts/verify-published-mcp.py 1.0.0
```

## Automation

Extend the existing tag-triggered release workflow only after the registry authentication method and publisher version are verified. The registry publication job must depend on successful PyPI publication and smoke tests, use scoped OIDC permissions where supported, and be safe to retry. Never publish from untrusted pull requests.
