# Experimental features

These features work today, but the [1.x stability guarantee](STABILITY.md) does not cover them: they can change in any release.

| | Feature | Since |
|---|---|---|
| 🪞 | **Proxy mode**: put the guard in front of a database MCP server you already run (checked against dbhub) | `1.0.0` |
| ✍️ | **Controlled writes**: opt-in `INSERT`/`UPDATE`/`DELETE` with a preview, human approval through MCP elicitation, a signed ledger and `undo` | `1.0.0` |
| 🧬 | **Allowlisted stored procedures**: `EXEC` and `CALL` with typed, context-bound parameters; no dynamic SQL | `1.0.0` |
| 🧪 | **Tainted sessions**: reading untrusted text closes sensitive tables to that session, a defense against prompt injection carried in your data | `1.0.0` |
| 💡 | **Query advice and health score**: tells the model how to write a cheaper, safer query instead of only refusing ([guide](ADVICE.md)) | `1.1.0` |
| 🏷️ | **Sensitive data classes**: `classify --sample N` finds PII-looking columns and maps classes to masking ([guide](CLASSES.md)) | `1.1.0` |
| 🔁 | **Policy diff for CI**: `sqlguardllm diff` runs your cases under a baseline and a candidate policy and shows what changed ([guide](POLICY_DIFF.md)) | `1.1.0` |
| 📈 | **Plan checks**: judge the `EXPLAIN` plan on PostgreSQL, MySQL, SQL Server, DuckDB and SQLite ([guide](PLAN_CHECKS.md)) | `1.1.0` |
| 📚 | **Verified queries**: a git-managed catalog the agent runs by id with typed parameters ([guide](CATALOG.md)) | `1.1.0` |
| 🧨 | **Red-team harness**: `sqlguardllm redteam` attacks a disposable database through your own policy ([guide](REDTEAM.md)) | `1.1.0` |
| 🕵️ | **Cross-query differencing check**: refuses an aggregate that differs from one already served to the session by too few rows ([design](DESIGN.md#mcp-row-budgets)) (MCP only) | `1.1.0` |
| 🔎 | **Literal check**: opt-in `literal_check` refuses (`sensitive_literal`) a query whose literal looks like a national id, card number, email, phone, bank account or credential, or equals a declared value ([guide](CLASSES.md#literals-in-a-query-literal_check)) | `1.2.0` |
| ✂️ | **Span redaction**: the `redact_spans` mask strategy keeps a free-text column and replaces emails, phones, SSNs, cards, IBANs and IPv4 addresses with typed placeholders at delivery ([guide](RESULT_DELIVERY.md#span-redaction-redact_spans-experimental)) | `1.2.0` |
| 🏭 | **Starter policies for ERPs**: `sqlguardllm init --erp odoo` writes a policy to review ([guide](ERP.md)) | `1.7.0` |
