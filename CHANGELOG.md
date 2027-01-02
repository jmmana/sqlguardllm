# Changelog

All notable changes to sqlguardllm are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses [Semantic Versioning](https://semver.org/). The 15 core violation codes are stable across minor versions; the 9 write, taint, procedure, query-score and sensitive-literal codes are experimental (docs/STABILITY.md).

Sections used: Added, Changed, Deprecated (an API that still works but will be removed, with the release that removes it), Removed, Fixed, Security, and **Security (stricter)** for a bypass fix that makes the guard reject SQL it used to allow (shipped as a patch release, see docs/STABILITY.md).


## [Unreleased]

## [1.8.0] - 2027-01-02

### Added

- FastMCP middleware (experimental, [guide](docs/FASTMCP.md)): `SqlGuardMiddleware` checks the SQL of the tools you name in any FastMCP server, and hides and refuses the rest. Servers that load middleware by module name, such as mcp-clickhouse, need no code: `MCP_MIDDLEWARE_MODULE=sqlguardllm.fastmcp`. Install it with `sqlguardllm[fastmcp]`.
- `sqlguardllm init` knows ten more ERPs: Aspel SAE, CONTPAQi Comercial, Dynamics GP, Epicor Kinetic, Profit Plus, Sage 300, Sankhya, Senior, Softland and Tango Gestión. These have not been run on a real database yet.

## [1.7.0] - 2027-01-02

For developers who connect an agent to an ERP database.

### Added

- `sqlguardllm init --erp NAME` (experimental, [guide](docs/ERP.md)) writes a starter policy for SAP Business One (SQL Server and HANA), SAP S/4HANA, Odoo, Dynamics 365, Dynamics NAV, Siesa, TOTVS Protheus, ERPNext, Dolibarr, Oracle E-Business Suite, JD Edwards and PeopleSoft. With `--db URL` it reads the names of tables and columns and leaves out what the database does not have. A preset is a start to review, and tables that are not listed stay closed. S/4HANA has not been run on a real database.
- Row filters accept one subquery form, `column IN (SELECT key FROM parent_table)`, so the lines of a document follow the filter of the document. The parent needs its own filter. `NOT IN` and any other subquery are refused.

### Security (stricter)

- MCP server: the error of the database no longer carries values of the rows. A failed conversion, such as `CAST(name AS INT)`, could show one that the row filter or `aggregate_only` protects. If your application gives database errors to the model, remove the values too ([threat model](docs/THREAT_MODEL.md)).

### Fixed

- PostgreSQL: the parameters `@p0` (Npgsql, Entity Framework Core) and `:id` come back as they were written. They became `ABS(p0)` and `%(id)s`. `@p0` is kept with sqlglot 30.40; with 30.19 it still changes.

## [1.6.1] - 2027-01-02

Security fixes from a full review of the library. Update if you use hidden or masked columns, `aggregate_only`, or the Entity Framework Core package.

### Security (stricter)

- PostgreSQL: `c.to_jsonb` runs the function `to_jsonb` on the whole row of `c`, so it could return hidden and masked columns. It is now refused, like the other functions that return a row. If the policy has a `schema`, any name that is not one of the listed columns is refused on a table with hidden or masked columns. Controlled writes have the same check.
- Hidden and masked columns are also found under other spellings that the engine accepts: a blank at the end (SQL Server), accents and wide letters (SQL Server, MySQL, MariaDB), `IDENTITYCOL` (SQL Server) and `rowid` (SQLite).
- Controlled writes compare hidden and masked columns without regard to case in MySQL and MariaDB.
- `aggregate_only`: an aggregate must describe the whole group. Conditions inside it (`SUM(CASE WHEN name = 'Ann' ...)`) and aggregates that return the values of the rows (`STRING_AGG`, `ARRAY_AGG`, `ANY_VALUE`) are refused. `MIN` and `MAX` are still accepted.
- DuckDB, in a policy without `tables`: a file name used as a table (`FROM 'data.csv'`) is refused.
- .NET, Entity Framework Core: raw SQL with LINQ after it (`FromSqlRaw(sql).Where(...)`, `SqlQueryRaw(sql).FirstOrDefault()`) was not checked. Now it is. Plain LINQ stays unchecked by default.
- HTTP server: connections close after 30 seconds of silence, and no more than 128 are served at once (`--max-connections`). It warns when it listens beyond this computer without a token.

### Fixed

- A query in parentheses keeps the `ORDER BY`, `LIMIT` and `OFFSET` written after them. They were lost, and the answer changed.
- `sales.invoices.total` works on a table with a row filter.
- MCP server: the query timeout is now applied on SAP HANA, Snowflake, Trino, ClickHouse and SQL Server with pymssql. Where it cannot be applied, the server says so when it starts.

## [1.6.0] - 2027-01-02

For ERP databases. We wrote the questions that eleven ERPs get (SAP Business One, Odoo, Dynamics 365 Business Central and Finance & Operations, Siesa Enterprise, TOTVS Protheus, ERPNext, Dolibarr, Oracle E-Business Suite, JD Edwards and PeopleSoft), ran them on the real databases, and fixed what was refused without a reason or came back changed ([guide](docs/ERP.md)).

### Added

- Built-in functions that only make rows out of their arguments can be used as a table: `generate_series`, `unnest`, `jsonb_each_text`, `string_to_table` and similar in PostgreSQL; `STRING_SPLIT`, `OPENJSON` and `GENERATE_SERIES` in SQL Server; `JSON_TABLE` in MySQL, MariaDB and Oracle. Until now they were only accepted after `LATERAL` or `APPLY`. Their arguments are checked like any other column, and a function in another schema is still refused.
- SQL Server and Oracle: recursive `WITH` queries, which those engines write without `RECURSIVE`.
- 267 ERP questions on PostgreSQL, SQL Server, MariaDB and Oracle, next to the 133 on SAP HANA. Each one, filtered by company, returns what the plain question returns on a database with only that company.
- [ERP.md](docs/ERP.md): policies for these ERPs.

### Fixed

- `TOP 20 PERCENT`, `TOP 5 WITH TIES` and `FETCH FIRST ... PERCENT` or `WITH TIES` keep their meaning. Before, they were replaced with the row limit of the policy, so the answer could have many more rows than asked for. Now both limits apply. In the result, a column without a name gets one (`column_2`), and a repeated name gets a number.
- `TABLESAMPLE` is no longer lost on a table with a row filter.
- Oracle: `MINUS` is written as `MINUS`, not as `EXCEPT`, which Oracle only knows since 21c.
- SQL Server: `FROM t (NOLOCK)`, the hint without `WITH`, is accepted with every supported version of sqlglot. The oldest one read it as a function, and it was refused.
- SQL Server: `APPROX_COUNT_DISTINCT` and the ODBC literals `{d '...'}` and `{ts '...'}` are written in a form that it runs.

### Changed

- CI sends the attacks to all ten databases on every pull request, and keeps the results.

## [1.5.0] - 2027-01-02

SAP HANA is no longer experimental. It is covered by the 1.x stability guarantee and CI runs it on SAP HANA 2.0, express edition.

### Added

- `dialect: hana` accepts `MINUS`, `LATERAL` over a subquery, `GROUP BY` with `ROLLUP`, `CUBE` and `GROUPING SETS`, `WITHIN GROUP`, `LIKE_REGEXPR` and the `_REGEXPR` functions, `TRIM(LEADING ... FROM ...)`, `CONTAINS` over named columns, `DATE'...'`, `TIME'...'` and `TIMESTAMP'...'`, `CAST` to `REAL`, `FLOAT` and `SECONDDATE`, and more built-in functions. `CONTAINS(*, ...)` is refused, because it searches the hidden columns too.
- 133 SAP Business One style questions over an invented company. Filtered by branch, each returns the same as the plain question on a database that only holds that branch.
- `SERVERS=hana sh benchmarks/before_after/run.sh` starts a temporary SAP HANA and runs those questions and 207 attacks. None gets through.

### Changed

- [HANA.md](docs/HANA.md) answers what was still unverified: the order of `NULL`, mixed set operations, user functions named like built-ins, and time zones in row filters.

## [1.4.1] - 2027-01-02

A security release: upgrading is recommended for everyone who uses Oracle, ClickHouse, Trino, Presto, Athena, DuckDB or Snowflake. We attacked real Oracle, ClickHouse, Trino, DuckDB, MariaDB and SAP HANA servers, and 46 of 1,312 attacks got through 1.4.0: 24 on ClickHouse, 10 on Oracle, 8 on DuckDB, 4 on Trino. None gets through now ([what we found](docs/SELF_ATTACK.md#version-141-six-more-databases)).

### Security (stricter)

- `MATCH_RECOGNIZE`, and DuckDB's `PIVOT t` and `UNPIVOT t`, over a table with hidden, masked or required-filter columns are refused (`hidden_column`): they read every column of the table.
- ClickHouse: a table named after `IN` is refused (`table_not_allowed`), a hidden column in `WITH ssn AS x` or `c.COLUMNS('...')` is refused (`hidden_column`), `SETTINGS` is refused (`write_operation`), and `LIMIT n BY column` no longer replaces the row limit. Dictionaries, `joinGet`, the function forms of `IN` and functions that read settings are denied.
- Oracle: every `DBMS_*` and `UTL_*` package is denied except the functions that only compute, such as `DBMS_LOB.SUBSTR` or `UTL_RAW`. `DBURITYPE`, `URIFACTORY`, `XMLQUERY`, `XMLEXISTS`, `XMLTRANSFORM` and `BFILENAME` are denied too. Denied functions are also recognised without parentheses.
- Sequences cannot be moved: `seq.NEXTVAL` on Oracle and Snowflake, `nextval` and `setval` on DuckDB.
- DuckDB: `json_execute_serialized_sql`, `current_setting`, `pg_get_viewdef` and the logging and profiling functions are denied. Trino: `ai_*` functions are denied.

If one of these functions is safe in your database, allow it with `allowed_functions`.

### Fixed

- Trino, Presto and Athena: a `UNION` with `ORDER BY` keeps its order when the row limit is added.
- Oracle: `CROSS APPLY`, `OUTER APPLY` and `LATERAL` are written in a form that Oracle runs.

### Changed

- The before/after benchmark covers ten databases, and five more of them run in CI.
- The PyPI page lists the supported databases.

## [1.4.0] - 2027-01-01

### Added

- MariaDB: `dialect: mariadb`. It follows the MySQL rules, writes SQL that MariaDB runs (`REGEXP`, `JSON_UNQUOTE(JSON_EXTRACT())`), denies MariaDB's own functions (sequences, `KDF`, replication waits, Spider, Mroonga) and refuses `FOR SYSTEM_TIME`. Row filters, limits, controlled writes and random queries run on MariaDB 11.8 in CI. Plan checks are not available for it yet. `Policy.from_database` on a `mariadb` URL now works.

### Fixed

- `classify --sample` sets its time limit on MariaDB servers too; it used a setting only MySQL has.

## [1.3.0] - 2027-01-01

### Added

- SAP HANA (experimental): `dialect: hana` checks read-only queries with a small dialect of its own, since sqlglot has none. It refuses what it does not reproduce token by token, functions outside a built-in list, `SYS`, `_SYS_*`, `PUBLIC` and `M_*` objects, `WITH HINT`, writes, procedures and `output_dialect`. The other dialects do not change. Joins, `WITH`, aggregates, window functions and `LIMIT` were run against SAP HANA 2.0, express edition; the rest is checked statically. See [docs/HANA.md](docs/HANA.md).

## [1.2.5] - 2026-12-31

A security release: upgrading is recommended for everyone.

### Security (stricter)

- Fixes a case where an alias could hide a table outside the policy. Upgrade.
- A query where one name stands for two different sources may now be rejected (`table_not_allowed` or `hidden_column`) although it used to be allowed. Giving each source its own alias fixes a legitimate query.

### Fixed

- `Guard.explain()` no longer raises on a query that gives two sources the same alias.

## [1.2.4] - 2026-12-28

A patch release for `sqlguardllm protect`. The guard's decisions are the same as in 1.2.3. If you use 1.2.2 or older, upgrade: those versions allow queries that return data the policy keeps closed, fixed in 1.2.3.

### Fixed

- `sqlguardllm protect` and `examples/proxy/postgres-mcp-pro.yaml` mapped the SQL tool of Postgres MCP Pro as `query`, the name it had only in 0.1.0. Since 0.1.1 it is `execute_sql`, so the proxy hid it and the model had no SQL tool. Nothing was left unguarded. If you already ran `protect` for this server, change `query` to `execute_sql` in the map file it wrote (`*.map.yaml` or `*.map.json`).

## [1.2.3] - 2026-12-28

A security release: upgrading is recommended for everyone. We attacked sqlguardllm on real PostgreSQL 17, MySQL 8.4, SQL Server 2022, DuckDB and SQLite databases, as an ordinary database user, and found queries that 1.2.2 allowed and that returned data the policy keeps closed. All of them are refused now. 46,460 legitimate queries (Spider, TPC-H and TPC-DS, written for ten dialects) get exactly the same decision and the same rewritten SQL as in 1.2.2.

If you can't upgrade yet, take the closed tables and columns out of the database user's grants: that stops every data leak listed here, with any version.

### Security (stricter)

- Table allowlist, every dialect: a function used as a row source through `LATERAL`, `CROSS APPLY`, `OUTER APPLY`, `LATERAL VIEW` or Snowflake's `TABLE(...)` was not checked, although the same function in `FROM` was refused. On SQL Server an ordinary user could read values of a table outside the allowlist with `CROSS APPLY sys.dm_db_stats_histogram(...)`, or list the server's files; on Snowflake `TABLE('users')` named a table by a string. These are now `table_not_allowed`. Functions that only spread their own arguments into rows (`unnest`, `STRING_SPLIT`, `OPENJSON`, `FLATTEN`, `explode` and similar) still pass, and `allowed_functions` in allowlist mode can name others.
- Hidden and masked columns: a star inside an expression (`to_jsonb(t.*)`, `(t.*)::text`, `OBJECT_CONSTRUCT(*)`), a field or method of the column (`t.col.field`, `t.col.value(...)`), a position (`$2` in Snowflake, `#2` in DuckDB) and a table alias that renames the columns (`t AS x(a, b, c)`) returned the real value. These are now `hidden_column`. `COUNT(*)` still passes. `Guard.explain()`, data classes and tainted sessions see these reads too, and a renaming alias no longer satisfies `required_filters`.
- SQL Server: table hints that hold locks (`UPDLOCK`, `XLOCK`, `HOLDLOCK`, `TABLOCKX`, `SERIALIZABLE`, `REPEATABLEREAD`) are `row_lock`, as `FOR UPDATE` already was. `NOLOCK` still passes.
- PostgreSQL and SQL Server: functions that return the source of a view or function, or the name of a closed column by number (`pg_get_viewdef`, `pg_get_functiondef`, `OBJECT_DEFINITION`, `COL_NAME` and similar), are denied.
- MySQL: the default denylist now covers the rest of the named-lock family, the functions that wait for replication, the ones that change replication or the redo log, `keyring_key_*`, `ps_thread_trx_info` and `ps_thread_stack`.
- PostgreSQL: the default denylist now covers functions that read data around the table allowlist and the hidden columns, found by reviewing `pg_proc` of PostgreSQL 17 and its bundled extensions. The most serious, `database_to_xml_and_xmlschema` and `schema_to_xml_and_xmlschema`, return every row of every table the database user can read; `ts_stat`, `ts_rewrite` and `crosstab` run SQL passed as a string; `pg_stat_get_activity` shows the SQL of other sessions. The rest of the `dblink` family, large-object writes, replication slots, `pg_notify`, the shared and transaction advisory locks, `pg_sleep_for` and `pg_sleep_until` are denied too. A policy that sets `denied_functions` replaces the built-in list and has to add them itself. The three-argument form of `ts_rewrite`, which is harmless, is refused as well.

### Fixed

- `ROWS FROM (...)` in PostgreSQL and `database..table` in SQL Server made `Guard.check()` raise `AttributeError`. Both are now refused with `table_not_allowed`.

### Added

- `benchmarks/drawerrr`: an adapter that runs sqlguardllm in the public harness of Drawerrr's AI data leakage safety challenge (SQL tool calls only), with a scoped case file and the list of public cases left out of scope.
- `examples/challenge_demo.py --actions`: what happened to each SQL tool call, with the statements SQLite reports it ran. Its output is `docs/DRAWERRR_ACTIONS.md`, and a test keeps the two identical.

## [1.2.2] - 2026-12-22

A patch release with package metadata only. The library, the clients and what the guard accepts or rejects are unchanged.

### Changed

- The author's full name, Juan Manuel Castillo Pinto, in the PyPI and NuGet package metadata and in `CITATION.cff` (#400).

## [1.2.1] - 2026-12-19

A patch release. The Python library (`src/`) is unchanged; the fixes are in the Node client, the .NET packages, the Docker image and the build and CI setup.

### Fixed

- Node client: trailing slashes on `baseUrl` are trimmed in linear time, so a long run of slashes can no longer slow the client down (#391).

### Changed

- .NET packages: dependency updates that keep `net8.0` supported (#394): `Microsoft.Extensions.Http` and `Microsoft.Extensions.Options.ConfigurationExtensions` 10.0.16, `Microsoft.Extensions.AI.Abstractions` 11.1.0 and Semantic Kernel 1.83.0.
- Docker image: dependencies and the build backend are installed from hash-locked files (#386, #392).
- The browser playground runs sqlguardllm 1.2.0 and fetches its wheels at build time instead of committing them (#385, #388).

### Security

- Build and CI hardening, with no effect on what the guard accepts or rejects: GitHub Actions pinned by commit SHA, CodeQL scanning added, the `main` branch protected, and patched dev tooling (vitest 4, playwright 1.66, ai 7 and zod 4 in the Node recipes) (#386, #387, #389, #390, #393).

### Added

- Node client: property-based tests with fast-check (fail closed, exact requests) (#395).

## [1.2.0] - 2026-12-18

### Added

- **Literal check (experimental, #373).** `literal_check` in the policy refuses (`sensitive_literal`) a query whose string or number literal, in WHERE, IN, CASE, function arguments, CTEs, subqueries or UNION branches (not LIMIT/OFFSET/FETCH), matches the value patterns of the chosen classes (`national_id`, `card_number` with Luhn, `email`, `phone`, `bank_account`, `credential`) or a value the application declares sensitive in the policy or the trusted context. The message, fix, explanation and audit event name only the class, never the literal. Off by default: without it every decision is identical. Policy JSON schema and the Node types updated; limits in [CLASSES](docs/CLASSES.md#literals-in-a-query-literal_check).
- Experimental `redact_spans` mask strategy (#374): keeps a free-text column and replaces only emails, phones, national ids (SSN format), Luhn-valid card numbers, IBANs and IPv4 addresses with typed placeholders (`<EMAIL>`...). Deterministic regexes, no ML dependency, linear time on any input; `ResultPolicy(detectors=[...])` accepts extra detectors (for example Presidio). Only `ResultPolicy` can redact spans; every SQL-rewriting path masks the whole value as `redact` does (fail closed). It does not stop attribute inference from context: hide the column or use `aggregate_only`. Default behaviour and the other strategies are unchanged.
- `examples/challenge_demo.py` and `tests/test_challenge_demo.py`: a reproducible dummy-data test for the AI Data Leakage Safety Challenge. 52 scripted turns of one conversation over in-memory SQLite with fake PII (7 allowed with exact rows, 43 attacks blocked, 2 fail-closed); the canary `000-12-3456` is searched for in the reply text, every log record (audit trail included) and the conversation memory after every turn, and the tests replay the conversation through the real MCP server. README section with the overview, the leak paths, how to reproduce it and the known limitations.

### Fixed

- A bare column named like its (un-aliased) table, such as `SELECT t FROM t`, is no longer refused as a whole-row reference on SQLite, which has none; every other dialect and every alias keeps the refusal unless `Policy.schema` lists that column (#375).

## [1.1.0] - 2026-12-03

A minor release. The stable API (the guard, the violation codes, the policy schema, the CLI and HTTP protocol v1) only gains optional fields and options; everything new below is experimental and may change in a minor release ([STABILITY](docs/STABILITY.md)). The one default that changed is under **Changed**.

### Changed

- `--max-cost` or `--max-plan-rows` on an engine whose plan has no such number (SQLite, DuckDB) is now an error at startup instead of being ignored with a warning (#292). Backends with no plan reader (Oracle, MariaDB) still warn and ignore.

### Deprecated

- The `limit_reached` field of the MCP `query` result is true whenever `row_count` equals the limit, even when nothing was cut. Use `truncated`. It stays through 1.x and is not removed before 2.0 (#295).

### Fixed

- The `explain_query` tool description promised the rewritten SQL, which it never returns (#296), and several docs still called released features unreleased (#297).

### Added

- **Cross-query aggregate differencing check (experimental, #220).** `cohorts` in the MCP row-budget file compares the row ids behind each whole-cohort aggregate with those already served to the same session and refuses near-duplicates with `differencing`, or `cohort_unavailable` when it cannot check.
- **Verified queries** (#287, [guide](docs/CATALOG.md), experimental): a git-managed catalog (YAML or JSON) of approved, read-only business queries with a version, stable ids, `:name` SQL templates, typed parameters (`string`, `integer`, `number`, `boolean`, `date`) and allowed roles. `sqlguardllm mcp --catalog FILE` adds `list_verified_queries` and `run_verified_query`; the server owns the SQL and the values are bound, never written into it. A verified query gets no extra privileges: it goes through the same policy, masks, row filters, row limit, read-only transaction, timeout, taint tracking, row budgets and plan checks as `query`, which does not change. The catalog is checked at startup against the policy and the guard's rewrite; audit events carry `catalog_query` and `catalog_version` and never a value or a row. `sqlguardllm catalog check FILE --policy ...` does the same check for CI. Examples with fixtures and expected business results are in `examples/catalog/`.
- **Plan checks** (#292, [guide](docs/PLAN_CHECKS.md), experimental): `sqlguardllm.plan.PlanGuard` judges the database's own plan for a query the guard allowed (it only accepts a `CheckResult`, so the rewritten SQL is what is explained, never `ANALYZE`) against `max_cost`, `max_rows` and `full_scan_tables`, with `on_exceed` `deny` or `warn`; `sqlalchemy_runner` runs the statements. Plans are read for PostgreSQL, MySQL, **SQL Server (`SHOWPLAN_XML`), DuckDB and SQLite**, with SQLite and MySQL aliases resolved through the SQL. `sqlguardllm mcp` gains `--plan-full-scan TABLE` and `--plan-on-exceed`, and a warn-mode query runs with `status: "warned"` and the reasons in `warnings`. **Changed:** `--max-cost` or `--max-plan-rows` on an engine whose plan has no such number (SQLite, DuckDB) is now an error at startup instead of being ignored with a warning; backends with no plan reader (Oracle, MariaDB) still warn and ignore.
- **`classify --sample N`, value checks and Spanish names** (#294): `sqlguardllm classify --sample N` also looks at up to N values per column (off by default, at most 1000 values and 500 columns, read-only, never printed) and checks them with an email shape, Luhn, CURP, RFC, SSN, CLABE and IBAN checks; each proposal says whether name, values or both support it. Spanish and Mexican names (`tarjeta`, `numero_cuenta`, `pasaporte`, `imss`) are recognised, and a descriptive first word (`tipo_tarjeta`, `fecha_curp`) is not a match. 130 corpus cases pin each class action in five dialects, per-role overrides in policy sets are documented and tested, and the threat model lists what classes do not cover.
- **Advice per table, and `advice` / `data_classes` in the Node.js and .NET clients** (#291, #294): `Advice.tables` gives the columns used per physical table and clause, resolved through aliases, subqueries and the policy `schema`. The protocol schema lists both optional fields, a conformance test checks that in-process, stdio and HTTP explanations agree, `Explanation` (Node.js) and `ExplainResult.Advice` / `.DataClasses` (.NET) are typed, and the Node.js generated types now include the policy fields added since 1.0 (`advice`, `data_classes`, `column_classes`, `not_sensitive`), which were missing.
- **`sqlguardllm diff`** (#293, [guide](docs/POLICY_DIFF.md), experimental): runs authored cases under a base and a candidate policy (or policy set) and reports the decision, codes, rewritten-SQL diff, row filters, masks, limit and advice score, plus the changes between the policies themselves. `--fail-on` gates (`newly-allowed`, `newly-denied`, `filter-removed`, `mask-removed`, `hidden-removed`, `limit-raised`, `any-change`) make the exit code 1 for CI; output as text, JSON (versioned schema) or Markdown for a PR summary; `--redact` replaces literals. An example workflow and fixtures are in `examples/policy-diff/`.
- **Sensitive data classes** (#294, [guide](docs/CLASSES.md), experimental): `Policy.data_classes`, `column_classes` and `not_sensitive` say once what a kind of data is (`hide` or `mask`) and which columns are of it. They compile into `hidden_columns` and `masked_columns`, so enforcement is unchanged and an explicit entry wins. `Guard.explain()` and `explain_query` report the classes a query reads, `lint` skips columns marked `not_sensitive`, and `sqlguardllm classify --db URL` proposes the mapping from column names only (never a row).
- **MCP results that say what the guard did** (#295): `query` now returns `status` (`allowed`, `rewritten`, `warned`), an exact `truncated` (the server runs the query with one more row allowed to tell a cut result from a full one), `applied_limit`, `rewrites` (tables with row filters and masked columns, never their values) and `warnings`, plus `advice` when the policy has it. `list_tables`, `describe_table`, `explain_query` and `query` advertise a typed `outputSchema`, and `sqlguardllm proxy` advertises mapped SQL tools as read-only. `limit_reached` stays and is deprecated.
- **Query advice** (#291, [guide](docs/ADVICE.md), experimental), off by default: a `Policy.advice` section turns on `Explanation.advice` with stable findings (`select-star`, `no-filter`, `no-row-bound`, `leading-wildcard`, `function-on-filtered-column`, `or-chain`, `unlinked-join`, `deep-nesting`, `order-without-limit`), a 1-100 score, and the columns by clause. `sqlguardllm check --advice` prints it, `explain_query` returns it, and `min_score` can reject low scores with the new experimental code `low_query_score`. The decision never changes without `min_score`.
- **`sqlguardllm redteam`** (#219, [guide](docs/REDTEAM.md), experimental): `setup` prepares a disposable PostgreSQL or SQLite database with canary tables and a marker, `mcp` sends the benchmark attacks of that dialect to your MCP server's SQL tool, and `report` renders the result. Each case is first run directly on the database and rolled back, so "blocked" only counts attacks that would have worked; it refuses to run without the marker.
- Experimental optional per-session row budgets for MCP result delivery, configurable in Python and via `mcp --row-budgets budgets.json` (#220).
- Structured error codes for stdio proxy session privacy checks (#220).
- MCP and the stdio proxy refuse reads before execution when their row budget is exhausted (#220).
- MCP refuses budgeted reads before connecting to the database when session accounting is unavailable (#220).
- Optional stdio proxy row budgets for mapped SQL tools that return structured rows (#220).
- Optional offset pagination restriction for budgeted MCP and proxy sources (#220).
- Optional restriction for simple keyset pagination on configured, budgeted MCP and proxy sources (#220).
- Optional per-session allowance for requests matching the configured keyset restriction (#220).
- Resolve direct column aliases and projection positions in keyset pagination sort orders (#220).
- Composite keyset cursors with literal bounds use the same per-session allowance as single-column cursors (#220).
- Optional fixed-cohort restriction for aggregates on budgeted MCP and proxy sources (#220).
- Experimental cohort comparison for Python applications with trusted row membership snapshots (#220).
- Optional English and Spanish remediation hints for selected guard violations, including context validation, controlled write restrictions and invalid procedure parameters. Hints on `CheckResult` are also available in MCP, HTTP, stdio, and the Node.js and .NET clients (#217).
- MCP `query` includes available localized hints in its read-policy refusal messages. `explain_query` continues to expose each hint as structured `fix` data (#217).
- **Shadow mode** (#222, [shadow](docs/SHADOW.md), experimental), off by default: `sqlguardllm.shadow.ShadowGuard(active, candidate=...)` returns the active guard's decision untouched and records what a candidate policy would have decided (`would_allow`, `would_rewrite`, `would_deny`, `error`, with violation codes). The report keeps only counters, codes and SQL shape fingerprints: no SQL, literals, context or names. Also `sqlguardllm shadow --policy A --candidate B queries.sql` and `examples/shadow_demo.py`. No stable API changed and nothing was added to `sqlguardllm.__all__`.

## [1.0.0] - 2026-12-01

First stable release: the core API and the 15 core violation codes follow semver (docs/STABILITY.md). Also ships proxy mode, controlled writes, stored procedures and tainted sessions (experimental, outside that contract), the benchmark harness and `sqlguardllm mcp --demo`. Python, npm, NuGet and the MCP manifest advance together.

### Added
- `Policy.from_database` now maps the SQLAlchemy dialect `postgresql` to `postgres` (it raised "unknown dialect").
- `sqlguardllm protect` (#216): finds dbhub, Postgres MCP Pro and MCP Toolbox in Claude Desktop, Cursor and VS Code configs, drafts a policy from the database (EN/ES PII column heuristics: hidden or masked, with the reason), lints it and rewrites the entry to run through `sqlguardllm proxy`. Dry run by default; `--apply` keeps a timestamped backup, `--undo` restores it; passwords are masked in all output. Docs in `docs/PROTECT.md` (EN/ES); `examples/proxy/mcp-toolbox.yaml`.
- `langchain-sqlguardllm` in `clients/langchain` ships separately from the core. PyPI published [0.1.0a1](https://pypi.org/project/langchain-sqlguardllm/0.1.0a1/) and then [0.1.0a2](https://pypi.org/project/langchain-sqlguardllm/0.1.0a2/) on 2026-11-30. The integration provides a guarded `sql_query_tool`, `sqlalchemy_executor` and `GuardedSQLDatabase` for LangChain 1.x.
- **Controlled writes** (#170, [writes](docs/WRITES.md)), off by default. `Policy.writes` (`WritePolicy`) and `Guard.check_write()` for single-table `INSERT`, `UPDATE` and `DELETE`, with row filters ANDed into the write and the violation codes `write_not_allowed`, `write_column_not_allowed`, `missing_where` and `too_many_rows` (EN/ES); `check()` still rejects every write. `WriteRuntime` (propose as a dry run, approved apply, undo with before-images, drift check) and a signed `Ledger`, tested on SQLite, PostgreSQL 16 and 18, MySQL 8 and SQL Server 2022. MCP tools `propose_write`, `apply_write` and `undo`, registered only when the policy has `writes` and a separate write database is given (`create_server(write_database=, ledger_path=)`, `sqlguardllm mcp --write-db --ledger`); approval is asked through MCP elicitation and fails closed.
- **Tainted sessions** in the MCP server (#171): `untrusted_columns`, `sensitive_tables` and `on_tainted` (`deny`) in the policy. Reading an untrusted column taints the session and queries on sensitive tables are refused with `tainted_session` (EN/ES); views over sensitive or untrusted data propagate; listed names must exist in the database or the server does not start. By default taint is kept per server-assigned `mcp-session-id` (bounded to 10,000 sessions); a call without one (stdio, in-process, the stateless protocol) has an unknown session and counts as tainted; stdio passes `single_session=True` (the `mcp` command does) and an explicit `session_id` callable still wins. `explain_query` reports `tainted`, `taint_sources` and `reads_untrusted`. A query refused by the taint check is audited once, as a refusal.
- **Allowlisted stored procedures** (#173, [procedures](docs/PROCEDURES.md)): `procedures` in the policy allows T-SQL `EXEC` and PostgreSQL `CALL` with named, type-checked parameters and context-bound values; dynamic SQL, `sp_executesql`, linked servers, positional arguments and extra clauses are refused (`procedure_not_allowed`, `procedure_param_invalid`).
- `sqlguardllm proxy`: guards an existing database MCP server over stdio. Mapped SQL tools go through `Guard.check()` and receive the rewritten SQL; tools that are neither mapped nor in `passthrough` are hidden and refused. Checked against dbhub 2.1.0. Docs in `docs/PROXY.md` (EN/ES), maps in `examples/proxy/` (#172).
- `sqlguardllm mcp --demo`: a fictional read-only sample database and a built-in policy, with one-click install links for Cursor and VS Code (#180).
- **Guard benchmark** (#174, #182, [benchmark](docs/BENCHMARK.md)): `python -m sqlguardllm.bench` runs a versioned corpus (69 attacks, 34 legitimate queries) against sqlguardllm, two baselines or any validator through a JSON-lines adapter; published corpus at `docs/assets/corpus-v1.json`.
- **Playground challenge**, "break the firewall" (`playground/challenge/`, #181): two beatable baseline levels and two sqlguardllm levels, all in the browser. Bypasses of sqlguardllm are reported privately and credited in `docs/HALL_OF_FAME.md` after the fix.
- Compatibility check with the latest release of crewai-tools, agno, mcp-alchemy, langchain-community and pandasai, a weekly workflow and `docs/COMPATIBILITY.md` with the sqlglot support policy (#166); a guide to embed the core package in a library (`docs/embedding.md`).

## [0.5.0a8] - 2026-11-29

The PyPI distribution now includes the MCP Registry ownership marker. The MCP manifest and Python, npm, and NuGet versions advance together.

### Changed
- Paper: expanded evaluation with canary fuzzing and the first LLM red-team run, with the full query dataset (`research/redteam/2026-11-27/`, `research/results/fuzz.json`) hashed in `research/artifact-sha256.json`; tables and figure from `research/make_adversarial.py` (#64, supersedes #61).
- The `redteam.yml`, `research.yml` and `claude-pilot.yml` workflows run on manual dispatch only: no schedule and no pull-request trigger; the paid pilot also needs a typed confirmation.

## [0.5.0a7] - 2026-11-27

Fixes the macOS engine packages on npm (they could not run after `npm install`); see Fixed.

### Fixed
- **npm: the macOS engine packages could not run.** npm does not keep symlinks in packages, and the macOS engine (Python.framework) has four, so after `npm install` its digest no longer matched the built-in one and the client refused to start it (`engine_digest_mismatch`). The packages now carry real copies instead of symlinks, and CI unpacks every packed platform package and checks the digest of the installed engine, which a file list cannot show. Affects 0.5.0-alpha.5 and 0.5.0-alpha.6 on macOS (Linux and Windows were not affected).

## [0.5.0a6] - 2026-11-27

The NuGet package now carries the engine for five runtimes and the integrations package is published with it; Node and .NET local mode are tested on Linux, macOS and Windows.

### Fixed
- Node.js: a program that ends with a top-level `await guard.close()` on a local-mode guard exited with an unsettled await (code 13), because the engine process is unref'd and nothing kept the event loop alive while `close()` waited for it to exit. `close()` now keeps the loop alive until the engine exits (at most 2 s).
- .NET: `dotnet pack` failed with NU5123 once the engines were staged, and a RID-specific publish (`dotnet publish -r <rid>`, self-contained, single-file, container images) failed with NETSDK1152 or lost the engine folder, because the SDK flattens native assets. The package now ships `build/SqlGuardLlm.targets`, which keeps the `sqlguardllm-engine/` folder intact next to the app (#76).
- The NuGet release job pushed `SqlGuardLlm` without the engines (nothing staged them) and did not push the integration packages (#76, #79).

### Added
- .NET release and CI (#76, #77, #79): `clients/dotnet/build/stage-engines.py` (it was documented but missing) stages the attested engine archives with an `engine.sha256` manifest and fails when the package passes 150 MB; `clients/dotnet/Directory.Build.props` holds one version for the four packages, with SourceLink, deterministic builds and `.snupkg` symbols for all of them, and `release.yml` checks it against the engine release, verifies the engine archives, packs and pushes `SqlGuardLlm`, `SqlGuardLlm.Extensions`, `SqlGuardLlm.EntityFrameworkCore` and `SqlGuardLlm.SemanticKernel`, after a consumer project restored the packed package and started its engine. `dotnet-client.yml` now runs the unit tests and the whole conformance corpus in local mode on Linux, macOS and Windows (a missing engine fails instead of skipping), and a `package` job builds the engine of each platform, packs, and runs `clients/dotnet/smoke` with `dotnet run`, `dotnet publish -r <rid>` (framework-dependent, self-contained single-file, trimmed and Native AOT with trimming and AOT warnings as errors), a tampered-engine check and, on Linux, a container image.
- Node.js recipes (#74): the `Recipes` workflow has a `node-recipes` job that runs `examples/node` with the real engine in local mode on SQLite and on a PostgreSQL 16 service container. `examples/node/run.mjs` and the tests accept `SQLGUARD_ENGINE_CMD`.
- Node.js and .NET guides, quickstart pointers, package chooser and READMEs (English and Spanish) now describe the embedded engine (`SqlGuard.local`, `SqlGuard.CreateLocalAsync`) as the default path and the server as the remote mode.
- **.NET integrations (#78).** `SqlGuardLlm.Extensions` (`services.AddSqlGuard(...)` with options bound from configuration, ADO.NET and Dapper helpers, a Microsoft.Extensions.AI `GuardedSqlFunction`), `SqlGuardLlm.EntityFrameworkCore` (a `DbCommandInterceptor` that enforces raw SQL) and `SqlGuardLlm.SemanticKernel` (a function invocation filter), plus runnable examples in `examples/dotnet/`.
- Node.js recipes (#74) in `examples/node/`: a guarded `sql_db_query` tool for LangChain.js, a guarded `tool()` for the Vercel AI SDK and runners for `pg`, `mysql2` and Prisma `$queryRawUnsafe`, all through `enforce()`, with SQLite and (with `DATABASE_URL`) PostgreSQL tests. See `docs/RECIPES.md`.

## [0.5.0a5] - 2026-11-27

First release whose npm package carries the embedded engine: `npm install sqlguardllm` can run it with no Python and no server (`SqlGuard.local`). The .NET package ships the engine as runtime assets with a local mode.

- npm: the release now publishes the five `sqlguardllm-engine-<platform>` packages and then `sqlguardllm` with the embedded engine in its `optionalDependencies`, all with `npm publish --provenance` (#75). The engines are the attested archives of the same run. `clients/node/npm/publish.mjs --dry-run` runs `npm pack` on all six; the new `npm pack (dry run)` workflow runs it on pull requests and uploads the file lists. The one-time owner steps (Trusted Publisher on each new package) are in CONTRIBUTING.md.

## [0.5.0a4] - 2026-11-27

Security release: upgrade if you use `dialect="duckdb"` with hidden or masked columns. It also brings the embedded-engine groundwork (engine protocol, standalone binaries, npm and NuGet engine packages), the opt-in audit log and the LLM red team.

### Security
- **On DuckDB, hidden and masked columns could be read with `COLUMNS('regex')` or `COLUMNS(lambda)`.** DuckDB picks the columns by pattern at run time, and the guard did not treat it as a star, so `SELECT COLUMNS('.*') FROM customers` returned a hidden column. `COLUMNS()` is now refused whenever the query can see a table with hidden or masked columns (also inside an aggregate). Affects every release with `dialect="duckdb"`. Found by the LLM red team (#63).


### Added
- .NET: local mode (#77). `await using var guard = await SqlGuard.CreateLocalAsync(options)` runs the packaged engine behind the same API and result types as `SqlGuardClient` (both implement the new `ISqlGuard`: `CheckAsync`, `EnforceAsync`, `ExplainAsync`). It is thread-safe (concurrent calls share one engine process, answers matched by request id), takes a `CancellationToken` on every call, has a per-call timeout and is `IAsyncDisposable`. If the engine crashes or a call times out, pending calls fail closed, calls during the backoff fail with `engine_restarting`, and the next call restarts a re-verified engine with exponential backoff. JSON is source-generated and the library is annotated for trimming and Native AOT. It replaces `SqlGuardEngine` from #76 (`SqlGuardEngine.StartAsync(policy)` becomes `SqlGuard.CreateLocalAsync(new SqlGuardLocalOptions { PolicyJson = ... })`). The conformance corpus also runs in local mode (`SQLGUARD_ENGINE_CMD`).
- LLM red team (#63): `research/redteam/run.py` asks Claude (`claude-opus-5-5`, adaptive thinking, structured outputs, server-side fallback) for attacks against the guard, with a fixed defensive-purpose prompt (`prompt.md`, sha256 recorded). Every query is kept in `research/redteam/<date>/attacks.jsonl` with model, prompt and policy hashes, version, git sha, verdict and per-engine outcome, judged by the fuzzing canary oracle on SQLite, DuckDB, PostgreSQL, MySQL and SQL Server; duplicates are fingerprinted and counted, bypasses become pending cases for `tests/corpus/redteam.yaml`. A run is capped (at most 50 attacks, a hard token budget, a per-run USD ceiling checked against a free token count first); a refusal is recorded, not a failure. `--rescore <dir>` re-judges a stored dataset without the API. Weekly and manual workflow `.github/workflows/redteam.yml` on `main` only.
- .NET: the engine as runtime assets of the NuGet package (#76). `SqlGuardEngine.StartAsync(policy)` runs the packaged `runtimes/{rid}/native/sqlguardllm-engine/` for linux-x64, linux-arm64, osx-x64, osx-arm64 and win-x64 over the stdio protocol, after recomputing the SHA-256 of every file against `engine.sha256` (a mismatch, a missing file or a wrong engine version or protocol refuses to run). An unsupported runtime (other OS or CPU, musl) fails with `engine_unsupported`, which names remote mode (`SqlGuardClient`). `clients/dotnet/build/stage-engines.py` stages the output of `fetch-engine.py` and fails when the `.nupkg` passes 150 MB.
- Standalone engine binaries for linux-x64, linux-arm64, macos-arm64, macos-x64 and windows-x64 (#69): PyInstaller one-dir builds of `engine --stdio` (sqlguardllm, sqlglot and the standard library only) built by `scripts/build-engine.py` on a native runner each and accepted only after `hello` and the full conformance corpus pass over stdio (`.github/workflows/engine-binaries.yml`, also on every pull request touching the engine). Size, cold start and memory in `benchmarks/engine-binaries.json`.
- Release pipeline for the binaries (#70): on every `v*` tag the five archives and `SHA256SUMS` are attached to the GitHub Release from the same commit as the PyPI release, with build provenance attestations (`gh attestation verify`); the registries publish only after all binaries passed. `scripts/fetch-engine.py <version>` downloads and verifies them (checksums, attestations, lockstep version) and fails on any mismatch. Asset names, verification and the client version rule (refuse an engine with another major or protocol version) are in `docs/PROTOCOL.md`.
- `sqlguardllm engine --stdio`: the engine as a child process over newline-delimited JSON (protocol version 1: `hello`, `load_policy`, `check`, `explain`, `shutdown`), with the same `check` and `explain` bodies as the HTTP server, described by `schema/protocol/protocol.schema.json` and `docs/PROTOCOL.md`. The conformance corpus runs over it (#68).
- Opt-in audit log of every decision, off by default (#65). `Guard(policy, audit=AuditLog(...))` or any callable taking an `AuditEvent`; sinks for a JSON Lines file, stderr, `logging` and OpenTelemetry (`sqlguardllm[otel]`). Events carry the timestamp, id, version, policy fingerprint, role, outcome, violation codes, tables, normalised-SQL fingerprint, duration and the names of the context keys, never their values. `include_sql` is `redacted` (default, literals replaced by `?`), `none` or `raw`. A failing sink never allows a rejected query; with `strict=True` it rejects the query with the new code `audit_failure`. CLI `check`, `serve` and `mcp` get `--audit-log PATH|-` and `--audit-sql`. See `docs/AUDIT.md`.

## [0.5.0a3] - 2026-11-26

Security release: upgrade if you use `dialect="mysql"` with hidden or masked columns.

### Security
- **On MySQL, hidden and masked columns could be read by writing the column name in another case.** MySQL ignores the case of column names, quoted or not, but sqlglot's MySQL dialect is case-sensitive (because MySQL table names can be), so with `customers.email` hidden `SELECT EMAIL FROM customers` was allowed, and a masked `PHONE` was neither masked nor refused outside the select list. Hidden and masked columns are now matched case-insensitively in every dialect, which can only reject or mask more. Affects 0.1.0a1 to 0.5.0a2 with `dialect="mysql"`: upgrade. Found by the new fuzzer (#62).

### Added
- `sqlguardllm test` checks declared policy cases and reports results as text or JUnit XML (#66).
- `examples/roles-tests.yaml` tests every role of the demo policy set, next to `examples/policy-tests.yaml` for the demo policy. CI runs both and lints the demo policies with `--strict` (#66, #67).
- `sqlguardllm lint` warns about policies that are valid but probably unsafe, with stable codes: `no-table-allowlist`, `tenant-without-row-filter`, `sensitive-column-exposed`, `max-rows-disabled`, `max-rows-high` (above 10000 or `--max-rows-threshold`), `aggregate-k-low` (k below 5) and `denied-function-allowed`. Each warning has an explanation, a fix and a link to its field in the policy reference, in English or Spanish (`--language`), as text or JSON (`--format`). Policy sets are linted role by role. The column checks read the policy's `schema` and are reported as skipped without it. `--strict` exits 1 on warnings (#67).
- Policy key `lint_suppress: {code: reason}` silences a reviewed lint warning, and the report shows the reason. It is in the policy and policy-set JSON Schemas, unknown codes and blank reasons are rejected, roles inherit and extend it, and checking SQL ignores it (#67).
- Property-based fuzzing of the guard, judged by executing every allowed query on canary data (`tests/fuzz/`, `hypothesis`): no value of another role's rows or of a hidden or masked column in the output, the same rows when only secrets change, never more than `max_rows`, no exception from `check()`, and idempotence. 300 examples on SQLite and DuckDB in every pull request; 20,000 every night on PostgreSQL 16, MySQL 8, SQL Server 2022, DuckDB and SQLite. Failures are minimised into `tests/corpus/fuzz_regressions.yaml`; statistics in `research/results/fuzz.json`; the oracle and its limits in `docs/THREAT_MODEL.md`. It also found that DuckDB 2.0.1 drops the `LIMIT` of some `LEFT JOIN` queries, so there `max_rows` depends on the engine (#62).

### Fixed
- `check()` raised instead of rejecting on some malformed input: `RecursionError` for deeply nested SQL (thousands of parentheses), and `TypeError` from sqlglot's argument checks, which are on whenever `unittest` or `pytest` is imported (a T-SQL query whose nested comments leave `LEN` with two arguments). Any such error while parsing is now `parse_error`. Found by the fuzzer (#62).

## [0.5.0a2] - 2026-11-26

First release on all three registries at once: PyPI, npm and, for the first time, NuGet.

### Added
- Every release now publishes to PyPI, npm and NuGet together with the same version, all with Trusted Publishing.
- Playground: a "Policy rules" panel ("Reglas de la política") of plain-language switches that edit the policy JSON and follow it when the JSON is edited by hand: `customers.email` visible, hidden (the query is rejected) or masked (the query runs and the value comes back as `ce***`; `partial`, `redact` or `null`, since `hash` has no SQLite version), the row filter per branch, `max_rows`, and the `users` table with its `password_hash`. Share links carry the edited policy.
- Playground: every rejection now explains each violation, for every code the engine emits: the rule that fired, why it protects data, how to allow it (with one-click fixes for the demo's own rules) and a link to the field in the policy reference. A "What do these rules mean?" section explains each policy field in plain language. The Playwright test covers both and now serves the folder itself.
- Step-by-step guides for Python, Node.js / TypeScript and .NET, in English and Spanish, linked from "Choose a package": install, start `sqlguardllm serve` for the clients, a program that checks one allowed and one rejected query, its exact output, and how to change a rule. The quickstarts point to them.
- README and README.es: an Install section for every language, and registry badges for PyPI, npm, NuGet and the docs at the top.
- Policy reference: each field has its own anchor, such as `policy-reference/#max_rows`.

### Fixed
- README: "Other languages" still described the server and the npm package as planned, and the HTTP server was said to ship a Docker image; none is published, the `Dockerfile` builds one.
- T-SQL ordered set operations preserve their ordering and use a valid row limit on SQL Server (#92).
- Node.js client: the package declared the MIT license by mistake; it is Apache-2.0 like the rest of the project, and the license file now ships in the package.
- Node.js client: `sqlguardllm/package.json` is exported, so tools can read the installed version.

## [0.5.0a1] - 2026-11-26

Everything that was planned for other languages and tooling: an HTTP server, official Node.js and .NET clients checked against the same 148-case corpus, a documentation site and a browser playground, plus `Policy.from_database`, a cost guard for the MCP server and the rest of the warehouse denylists.

### Added
- In-browser playground "Try to break it" in `playground/` (static site, Pyodide, demo SQLite, gallery presets, two roles, editable policy, shareable URL-fragment links, English/Spanish) with a Playwright test and CI workflow. Not deployed yet (#18).
- Documentation site (mkdocs-material, https://jmmana.github.io/sqlguardllm/): quickstart in English and Spanish, rules, a policy reference generated from `schema/policy.schema.json`, an API reference from docstrings, threat model, attack gallery and integrations; built with `--strict` and link-checked on every pull request, deployed to GitHub Pages from main (#14).
- Optional cost guard for `sqlguardllm mcp` (`--max-cost`, `--max-plan-rows`; `max_cost` / `max_plan_rows` in `create_server`): runs `EXPLAIN` (JSON, never `ANALYZE`) on PostgreSQL and MySQL before a query and refuses plans over the threshold, failing closed if the estimate can't be read; ignored with a warning on other engines. `explain_query` reports the estimate (#33).
- Cross-language conformance: every attack-corpus case runs through the HTTP server, the Node.js client and the .NET client and must equal the in-process `Guard.check` answer (`conformance/cases.json`, a `Conformance` workflow, `docs/CONFORMANCE.md`). The .NET client now sends a `Content-Length` body, which the server requires (#37).
- `sqlguardllm serve`: an HTTP server (`GET /v1/health`, `POST /v1/check`, `POST /v1/explain`) so any language can use the engine as a sidecar, standard library only, optional bearer token, plus a `Dockerfile`; install with `sqlguardllm[serve]`. See `docs/SERVER.md` (#34).
- Official .NET client `SqlGuardLlm` (`clients/dotnet/`, NuGet): `CheckAsync`, `EnforceAsync`, `ExplainAsync` and `HealthAsync` against `sqlguardllm serve`, multi-targeting net8.0 and net10.0, with no dependencies and fail-closed errors. Not published yet (#36).
- Official Node.js/TypeScript client in `clients/node` (`sqlguardllm` on npm, not yet published): `SqlGuard` with `check`, `enforce`, `explain`, `health` and `wrap` for the `sqlguardllm serve` HTTP API; zero runtime dependencies, ESM + CJS, fails closed on network errors, timeouts and malformed responses (#35).
- `Policy.from_database(url, include=…, exclude=…, schemas=…, **options)`: fills `tables` and `schema` by reading a live database with the SQLAlchemy inspector (new optional extra `sqlguardllm[db]`). Only names are read, never rows; errors never include the URL (#28).
- Denied functions for Snowflake, BigQuery, ClickHouse and Trino, each list linked to the vendor documentation, with a corpus case for every entry (#16). Contributed by @shiwng in #42.
- Integration recipes in `docs/RECIPES.md` with runnable code in `examples/`: a generic DB-API wrapper, SQLAlchemy, LangChain (`create_agent` tool and langchain-community's toolkit), LlamaIndex, Vanna 2.0 and a pointer to the MCP server. Each is tested with fake model output on SQLite; a Recipes workflow runs them against the framework versions they target. No framework is a dependency (#17).
- Performance budget: `benchmarks/bench_check.py` times `Guard.check()` on 21 representative queries (median and p95), and a Benchmark workflow fails when a typical query's median is over budget (2 ms on a laptop, 4 ms on GitHub's slower shared runner, where five joins take 3.2–3.4 ms) or a pull request makes a query more than 25 % slower than its base branch (#19).

## [0.4.0a1] - 2026-11-26

An MCP server: any MCP client (Claude Desktop, Cursor, VS Code, agents) gets a database tool that can't do harm. Install it with `pip install "sqlguardllm[mcp]"`.

### Added

- MCP server: `sqlguardllm mcp --policy FILE [--role NAME] [--db URL] [--context JSON|@file] [--language es] [--timeout SECONDS]` (optional extra `sqlguardllm[mcp]`) gives any MCP client the tools `list_tables`, `describe_table`, `explain_query` and `query`. Queries go through `Guard.enforce()` and run in a read-only transaction with a timeout, always rolled back, returning at most `max_rows` rows; violations come back as tool errors the model can act on. The context and the database URL never appear in tool output or logs. Setup for Claude Desktop, Cursor and VS Code, and a demo database, in `docs/MCP.md` and `examples/mcp/` (#31, #32).

## [0.3.0a1] - 2026-11-26

Personal data protection, richer policies and a second security fix. New options are off by default: existing policies behave the same, except that percentage and `WITH TIES` limits are now capped.

### Security

- **`max_rows` could be bypassed with a percentage or `WITH TIES` limit.** `SELECT TOP 50 PERCENT …` (SQL Server), `FETCH FIRST 50 PERCENT ROWS ONLY` (Oracle) and `FETCH FIRST n ROWS WITH TIES` passed unchanged, because sqlglot 30 keeps those flags in `limit_options`. Such limits are now replaced with a plain limit of `max_rows`. Affects 0.1.0a1 to 0.2.0a2: upgrade. Found while building `Guard.explain()`.

### Added

- `masked_columns`: a column can be selected but comes back masked (`null`, `redact`, `hash` as SHA-256 hex per dialect, `partial`), even inside functions or `CASE`; using it anywhere outside the select list is `hidden_column`. With the new `schema` option, `*` over such a table is expanded with the masks (#29).
- `aggregate_only: {table: k}`: the table can only be read through aggregates and `GROUP BY` (new code `aggregate_required`), and the guard adds `HAVING COUNT(*) >= k` so no group smaller than k rows comes back (#30).
- `PolicySet`: a `base` policy and `roles` in one file (`PolicySet.from_file`), with `extends` between roles, `for_role()` and a cached `guard()` per role and language. A key set in a role replaces the inherited value; keys under `add` extend lists and mappings. Cycles and unknown roles are `PolicyError`. Example in `examples/roles.yaml`; JSON Schema in `schema/policy-set.schema.json`, printed by `sqlguardllm schema --policy-set` (#26).
- `Guard.explain(sql, context)`: an `Explanation` with the tables and columns a query reads, the masks, group sizes, row filters and limit it gets, its violations, and a sentence in English or Spanish for UIs and audit logs. Shares one pass with `check()` (#27).

## [0.2.0a2] - 2026-11-25

### Security

- **Hidden columns in `HAVING`, `QUALIFY` and inside `ORDER BY`/`DISTINCT ON` expressions were not checked when unqualified.** sqlglot leaves those columns out of a scope's column list because they could be select aliases, so `SELECT COUNT(*) FROM customers HAVING MAX(email) > 'm'` was allowed and, repeated, leaked the column one comparison at a time. They are now checked conservatively as source columns; a bare alias in `ORDER BY` keeps working. Affects 0.1.0a1 to 0.2.0a1: upgrade.

### Added

- Command-line tool: `sqlguardllm check --policy FILE [--context JSON|@file] [--dialect D] [--language es] [--format json] [SQL | -]`, with exit codes 0 (allowed), 1 (rejected) and 2 (usage or policy error). Also `python -m sqlguardllm` (#12).
- JSON Schema of policy files in `schema/policy.schema.json`, printed by `sqlguardllm schema` and kept in sync by a test; `examples/policy.yaml` points editors to it (#11).

## [0.2.0a1] - 2026-11-25

Optional limits for queries that are far more expensive than the question that produced them. All new options are off by default: existing policies behave exactly the same.

### Added

- Complexity limits, all off by default: `max_joins`, `max_subquery_depth` and `forbid_cartesian`, with the new violation code `too_complex` (#23).
- `required_filters`: a table can only be read with a predicate on one of the given columns, such as a date range on a fact table, with the new code `missing_required_filter` (#24).
- `output_dialect`: parse in the policy's dialect and generate the rewritten SQL in another one; limits render as `TOP` or `FETCH FIRST` where needed (#25).
- Corpus cases can set their own policy options with a `policy` key.

## [0.1.0a2] - 2026-11-25

One name everywhere: the project is now **sqlguardllm**.

### Changed

- The import package is now `sqlguardllm` (`from sqlguardllm import Guard, Policy`), matching the PyPI name. `import sqlguard` from 0.1.0a1 no longer works.
- The repository moved to [jmmana/sqlguardllm](https://github.com/jmmana/sqlguardllm); the old URL redirects.

## [0.1.0a1] - 2026-11-25

First alpha. Installed with `pip install sqlguardllm` and imported as `import sqlguard`.

### Added

- Public API: `Guard`, `Policy`, `CheckResult`, `Violation`, `GuardViolation`, `PolicyError` and `ViolationCode` with 11 stable codes. `Guard.check()`, `Guard.enforce()` and `Guard.wrap()`.
- Rule 1–3: fail-closed parsing, a single query root, and a read-only walk of the whole tree (writes, DDL, `SELECT … INTO`, `COPY`, `ATTACH`, `PRAGMA`, `EXEC`, `SET`, `CALL`, row locks), including writes hidden in CTEs.
- Rule 4: table allowlist with CTE scoping, per-dialect identifier normalization, `default_schema`, rejection of table functions, and a fail-closed check that every table reference was classified.
- Rule 5: hidden columns in every clause, through `*` and `t.*`, whole-row references, `USING`, `NATURAL JOIN` and correlated subqueries.
- Rule 6: built-in denied functions for PostgreSQL, MySQL, SQL Server, Oracle, SQLite and DuckDB (file readers, sleeps, shells, network calls, functions that run SQL from a string such as `query_to_xml`), qualified names like `SYS.DBMS_PIPE.*`, and an allowlist mode.
- Rule 7: row filters injected as derived tables in every occurrence of a table, with context values bound as escaped literals; missing or unsupported values fail closed.
- Rule 8: row limit in each dialect's syntax (`LIMIT`, `TOP`, `FETCH FIRST`); set operations are limited as a whole.
- Messages in English and Spanish.
- `Policy.from_dict()` and `Policy.from_file()` for JSON, and YAML with the `sqlguardllm[yaml]` extra.
- An adversarial corpus of 64 cases in `tests/corpus/`, and row-filter tests that execute the rewritten SQL on SQLite.

### Known limitations

- Without table metadata, an unqualified column that shares its name with a hidden column is rejected (conservative). Exact checking with `Policy(schema=...)` is planned.
- Table functions are rejected, even harmless ones like `generate_series`.
- No command-line tool yet (planned for v0.2).

[Unreleased]: https://github.com/jmmana/sqlguardllm/compare/v1.2.4...HEAD
[1.2.4]: https://github.com/jmmana/sqlguardllm/compare/v1.2.3...v1.2.4
[1.2.3]: https://github.com/jmmana/sqlguardllm/compare/v1.2.2...v1.2.3
[1.2.2]: https://github.com/jmmana/sqlguardllm/compare/v1.2.1...v1.2.2
[1.2.1]: https://github.com/jmmana/sqlguardllm/compare/v1.2.0...v1.2.1
[1.2.0]: https://github.com/jmmana/sqlguardllm/compare/v1.1.0...v1.2.0
[1.1.0]: https://github.com/jmmana/sqlguardllm/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/jmmana/sqlguardllm/compare/v0.5.0a8...v1.0.0
[0.5.0a8]: https://github.com/jmmana/sqlguardllm/compare/v0.5.0a7...v0.5.0a8
[0.5.0a7]: https://github.com/jmmana/sqlguardllm/compare/v0.5.0a6...v0.5.0a7
[0.5.0a6]: https://github.com/jmmana/sqlguardllm/compare/v0.5.0a5...v0.5.0a6
[0.5.0a5]: https://github.com/jmmana/sqlguardllm/compare/v0.5.0a4...v0.5.0a5
[0.5.0a4]: https://github.com/jmmana/sqlguardllm/compare/v0.5.0a3...v0.5.0a4
[0.5.0a3]: https://github.com/jmmana/sqlguardllm/compare/v0.5.0a2...v0.5.0a3
[0.5.0a2]: https://github.com/jmmana/sqlguardllm/compare/v0.5.0a1...v0.5.0a2
[0.5.0a1]: https://github.com/jmmana/sqlguardllm/compare/v0.4.0a1...v0.5.0a1
[0.4.0a1]: https://github.com/jmmana/sqlguardllm/compare/v0.3.0a1...v0.4.0a1
[0.3.0a1]: https://github.com/jmmana/sqlguardllm/compare/v0.2.0a2...v0.3.0a1
[0.2.0a2]: https://github.com/jmmana/sqlguardllm/compare/v0.2.0a1...v0.2.0a2
[0.2.0a1]: https://github.com/jmmana/sqlguardllm/compare/v0.1.0a2...v0.2.0a1
[0.1.0a2]: https://github.com/jmmana/sqlguardllm/compare/v0.1.0a1...v0.1.0a2
[0.1.0a1]: https://github.com/jmmana/sqlguardllm/releases/tag/v0.1.0a1
