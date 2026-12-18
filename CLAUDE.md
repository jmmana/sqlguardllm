# Claude Code

Follow [AGENTS.md](AGENTS.md).

## WarSkills

Use the [WarSkills](https://github.com/jmmana/WarSkills) that fit the task. If this project's own rules differ, this project's rules win.

- **war-token-optimizer**: pick the model and delegate. Haiku explores and checks, Sonnet implements, and Opus is only for a short plan or a final review. Always pass `model` when launching a subagent.
- **war-naming** and **war-reuse-first**: for every new or renamed file, function or variable. Search before writing a new function.
- **war-file-splitter**: when a file grows too large or mixes responsibilities.
- **war-test-triage**: run only the affected tests and summarize failures in a few lines.
- **war-public-ready**: before every push to a public repository and before each release.
- **war-readme** and **war-release**: when changing the README or shipping a version.
- **war-size-budget**, **war-polyglot-sdk** and **war-mcp-server**: when the task is about bundle size, a multi-language SDK or an MCP server.
