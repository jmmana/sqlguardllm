# Adoption dashboard

Snapshot date **2026-11-29** (UTC).
Download totals are events recorded by each registry and use different windows.
An em dash indicates unavailable data.

| Metric | Latest | Source and definition |
| --- | ---: | --- |
| Stars | 9 | [GitHub repository](https://api.github.com/repos/jmmana/sqlguardllm) |
| Forks | 1 | [GitHub repository](https://api.github.com/repos/jmmana/sqlguardllm) |
| External contributors | 0 | [GitHub contributors](https://api.github.com/repos/jmmana/sqlguardllm/contributors), excluding the maintainer and bots |
| npm downloads | 1,347 | [npm downloads API](https://api.npmjs.org/downloads/point/last-month/sqlguardllm), 2026-10-30 to 2026-11-28 |
| PyPI downloads | 1,592 | [PyPI Stats](https://pypistats.org/api/packages/sqlguardllm/recent), reported rolling month |
| NuGet downloads | — | [NuGet Search](https://azuresearch-usnc.nuget.org/query?q=packageid%3ASqlGuardLlm&prerelease=true) and its [second region](https://azuresearch-ussc.nuget.org/query?q=packageid%3ASqlGuardLlm&prerelease=true), the larger lifetime count of the core package |
| Public directory listings | 2 | [Distribution tracker](https://github.com/jmmana/sqlguardllm/issues/132) and [MCP Registry](https://registry.modelcontextprotocol.io/v0.1/servers/io.github.jmmana%2Fsqlguardllm/versions/latest) |
| Verified integrations | — | [Python MCP SDK stdio](https://github.com/jmmana/sqlguardllm/issues/148) · [LangChain](https://github.com/jmmana/sqlguardllm/issues/169) |

## 90-day comparison

Baseline **2026-11-29** (UTC). Waiting for the first snapshot on or after **2027-02-27** (UTC).

## Snapshots

The scheduled Docs workflow keeps the published baseline and carries later snapshots forward. The public history is used if the previous CI artifact is unavailable. For captures on the same UTC date, the latest successful value is kept for each metric. npm values must also describe the same download window.

| Date | Stars | Forks | External contributors | npm downloads | PyPI downloads | NuGet downloads | Public directory listings | Verified integrations |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2026-11-29 | 9 | 1 | 0 | 1,347 | 1,592 | — | 2 | — |

## Verification

Directory counts use the confirmed public listings below and include the official MCP Registry when its entry is active. See the [distribution tracker](MCP_DISTRIBUTION.md#distribution-tracker) for dated evidence.

Confirmed listings: [AgentRank](https://agentrank-ai.com/tool/jmmana--sqlguardllm/) · [Glama](https://glama.ai/mcp/servers/jmmana/sqlguardllm) · [M8ven](https://m8ven.ai/mcp/jmmana/sqlguardllm) · [nl2sql.ai](https://nl2sql.ai/tools/sqlguardllm)

New snapshots count integrations with recorded end-to-end runtime evidence. The history keeps the counts recorded on each capture date. See the [integration guide](INTEGRATIONS.md) for additional recipes.

## Upstream integration outcomes

Track changes in [the upstream adoption epic](https://github.com/jmmana/sqlguardllm/issues/164).

| Project | Status | Evidence |
| --- | --- | --- |
| mcp-alchemy | Proposed, awaiting maintainer response | [Upstream issue](https://github.com/runekaagaard/mcp-alchemy/issues/44) |
| Agno | Contribution inquiry, awaiting maintainer response | [Upstream comment](https://github.com/agno-agi/agno/issues/8643#issuecomment-7288071144) |
| LangChain | Package installation and runtime verified. Provider listing verified on December 3, 2026 | [Provider catalog](https://docs.langchain.com/oss/python/integrations/providers/all_providers) · [Installation and runtime evidence](https://github.com/jmmana/sqlguardllm/issues/169) |
| CrewAI | Dependency resolution passed, upstream contribution pending | [Compatibility CI](https://github.com/jmmana/sqlguardllm/actions/runs/46486253354) |
| pandas-ai | Dependency conflict blocks adoption | [Compatibility notes](COMPATIBILITY.md) |

[Download snapshot history](assets/adoption-history.json) · [Adoption tracking issue](https://github.com/jmmana/sqlguardllm/issues/147)
