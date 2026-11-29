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

| Channel | Issue | Status |
| --- | --- | --- |
| Official MCP Registry | #135 | Not submitted |
| Awesome MCP Servers | #137 | Not submitted |
| Glama | #138 | Not verified |
| MCP.so | #139 | Not verified |
| Smithery | #140 | Not verified |
| PulseMCP | #141 | Not verified |
| Additional directories | #142 | Not verified |
| M8ven | #143 | Not verified |
| AI security directories | #144 | Not verified |

For each channel record the public listing URL, submission date, acceptance date, tested installation command, and evidence. Check existing listings and current contribution rules before submitting. Do not add badges for unverified listings.

## Automation

Extend the existing tag-triggered release workflow only after the registry authentication method and publisher version are verified. The registry publication job must depend on successful PyPI publication and smoke tests, use scoped OIDC permissions where supported, and be safe to retry. Never publish from untrusted pull requests.
