# Threat model

*Español: [es/THREAT_MODEL.md](es/THREAT_MODEL.md)*

## What we protect

The confidentiality and integrity of a database that an application exposes to SQL written by an untrusted source: an LLM, an agent, a plugin or an end user.

## The attacker

We assume the attacker **fully controls the SQL string**. That is the realistic worst case for LLM apps: through prompt injection (in the question, in documents, or in rows of the database itself) or plain model error, any SQL can come out of the model.

The attacker does **not** control the `Policy`, the `context` passed to `check()`, or the database credentials. Those come from the application.

## What sqlguardllm guarantees

If `check()` returns `ok`, the returned SQL:

1. Is a single query whose syntax tree contains no write, DDL, locking or session-changing node.
2. Reads only allowlisted tables, never a hidden column (directly, through `*`, or in a predicate), and calls no denied function.
3. Sees only the rows allowed by the row filters, bound to the values in `context`.
4. Returns at most `max_rows` rows.

And if anything can't be understood, `check()` rejects it.

## What it does not protect against

| Risk | Why it's out of scope | What to do |
|---|---|---|
| **Missing database permissions** | sqlguardllm is a layer above the database, not a replacement | Always connect with a read-only user limited to the needed tables |
| **Expensive queries** | Cost depends on data and plans, not on syntax | Statement timeouts, a read replica, resource limits per user |
| **Parser differentials** | sqlglot may understand a statement differently from the real engine | sqlguardllm regenerates the SQL from the validated tree, rejects unsupported syntax, and the corpus is run against real engines (v0.2). Report any differential as a vulnerability |
| **Sensitive data the policy does not name** | Hidden, masked and [classified](CLASSES.md) columns are named columns: a sensitive column with an innocent name, or a sensitive value inside a JSON or free-text column, is not protected, and a class does not stop inference with `COUNT` or `SUM` over the column (next row, [#220](https://github.com/jmmana/sqlguardllm/issues/220)) | Run `sqlguardllm classify --sample` and review the proposal, then keep the policy under review; hide or mask whole columns that can hold personal data; Spanish: [es/THREAT_MODEL.md](es/THREAT_MODEL.md) and [es/CLASSES.md](es/CLASSES.md#lo-que-no-cubre) |
| **Inference through allowed data** | Aggregates and filters over allowed columns can reveal facts about hidden ones if they are correlated | Hide correlated columns too, or expose a view without them |
| **Side effects of allowed functions** | Any function may have side effects, especially user-defined ones | Use `function_policy="allowlist"` when your database has UDFs. Oracle can call one without parentheses, and then it looks like a column and the allowlist does not see it: name it in `extra_denied_functions` and do not grant it to the account |
| **Database error messages** | `CAST(name AS INT)` fails with the value in the message, and the database can read a row before the row filter leaves it out | Do not give the text of database errors to the model. The MCP server removes the values; if your application runs the SQL, do the same. Whether a query fails still says something about the data |
| **Timing side channels** | Out of scope for a syntax-level guard | Timeouts, rate limits |
| **A wrong policy** | sqlguardllm enforces the policy it is given | Review policies like code; test them with the CLI |
| **Prompt injection itself** | sqlguardllm doesn't read natural language | It makes a successful injection harmless *for data access*; other effects (wrong answers) remain |
| **Injection carried in query results** | A row can tell the model to read a sensitive table, and that read is a valid query | In the MCP server, list `untrusted_columns` and `sensitive_tables`: reading an untrusted column taints the session and sensitive tables are then refused (`tainted_session`). It cuts exfiltration only: it doesn't stop other misleading of the model, doesn't cover untrusted data in unlisted columns, and the taint lasts as long as the server process ([MCP](MCP.md#tainted-sessions-prompt-injection-in-query-results)) |
| **Writes (opt-in)** | With `writes` set, `Guard.check_write()` allows single-table `INSERT`, `UPDATE` and `DELETE` only. A write hidden in a CTE, a subquery, `OUTPUT ... INTO` another table, `RETURNING`, `UPDATE ... FROM` or a second statement is rejected, and any statement argument it doesn't know is rejected too. Row filters are ANDed in with the user predicate parenthesized ([writes](WRITES.md)) | Triggers run engine-side and can change other tables: use a separate write credential with minimal grants. A `WHERE 1 = 1` passes `require_where`: rely on `max_rows` checked against the real count and on the row filter. Execution is in `write_runtime.py` and the MCP tools (`propose_write`, `apply_write`, `undo`, only when a separate write database is configured): `propose` never runs the write, `apply` needs an accepted approval (a missing, declined or malformed one refuses), re-checks the policy, the row count and the primary-key set inside the transaction, and records before and after images in a ledger whose records are HMAC-signed; `undo` re-validates the policy and the columns and refuses on drift. Limits: the ledger holds row data (DELETE images include hidden columns), SQLite has no row lock, a trigger that changes the driver's row count makes `apply` refuse, and `approval: none` applies without a person (it is audited as `waived`) |

## Assumptions

- The sqlglot version in use is within the tested range.
- The application passes the **authenticated** user's attributes in `context`, never values taken from the model's output.
- The `Policy` is defined by the application owner, not built from user input.

## Reporting

A way to make `check()` return `ok` for SQL that breaks one of the four guarantees above is a security vulnerability. Report it privately: [SECURITY.md](../SECURITY.md).

## Agent integrations / Integraciones para agentes

- **MCP proxy.** Enforcement covers the configured SQL argument of mapped tools. Review passthrough tools separately, restrict the upstream database credential, and give the client access only through the proxy. See the [proxy guide](PROXY.md#security-notes).
- **Stored procedures.** Allowlisted calls use typed arguments and may bind values from trusted context. The procedure body runs with its database permissions, outside the guard's row filters. Review each procedure before allowlisting it. See the [procedure guide](PROCEDURES.md#security).
- **Validation.** See the [agent safety index](AGENT_SAFETY_VALIDATION.md) for regression cases, engine tests and demos. The benchmark measures decisions on its corpus. The separate engine smoke test verifies that a permitted read returns the expected filtered rows.

- **Proxy MCP.** La política cubre el argumento SQL configurado de cada herramienta mapeada. Revisa por separado las herramientas de paso directo, restringe los permisos de la credencial de base de datos y conecta el cliente solo al proxy. Consulta la [guía del proxy](es/PROXY.md).
- **Procedimientos almacenados.** Las llamadas permitidas usan argumentos tipados y pueden vincular valores del contexto confiable. El cuerpo se ejecuta con sus permisos de base de datos, fuera de los filtros por fila del guard. Revisa cada procedimiento antes de permitirlo. Consulta la [guía de procedimientos](PROCEDURES.md#security).
- **Validación.** El [índice de seguridad para agentes](AGENT_SAFETY_VALIDATION.md) enlaza las regresiones, pruebas con motores y demostraciones. El benchmark mide decisiones sobre su corpus. La prueba con motores verifica por separado que una lectura permitida devuelva las filas filtradas esperadas.

## Parser differentials found

Places where sqlglot's tree did not say what the real engine would do. Each was fixed and has a corpus case.

| Found | What happened | Fix |
|---|---|---|
| Unqualified columns in `HAVING`, `QUALIFY` and expressions of `ORDER BY` / `DISTINCT ON` (0.2.0a2) | sqlglot leaves them out of `Scope.columns` because they could be select aliases, so `HAVING MAX(email) > 'm'` skipped the hidden-column rule | `scope_columns()` adds them back and checks them as source columns |
| `TOP n PERCENT`, `FETCH FIRST n PERCENT` and `WITH TIES` (0.3.0a1) | sqlglot keeps the flags in `limit_options`; the limit rule looked elsewhere, so `max_rows` was bypassed | Any inexact limit is replaced with a plain limit of `max_rows` |
| Column names in another case on MySQL (fixed, found by the fuzzer) | MySQL ignores the case of column names, even quoted, but sqlglot's MySQL dialect is case-sensitive (MySQL table names can be), so `SELECT EMAIL FROM customers` skipped the hidden-column rule and `PHONE` skipped masking | Hidden and masked columns are matched case-insensitively in every dialect, which can only reject or mask more |

The baseline attacks and allowed queries run in every supported dialect (`tests/test_dialect_matrix.py`), and the rewritten SQL runs on PostgreSQL 16, MySQL 8, MariaDB 11.8, SQL Server 2022, DuckDB and SQLite (`tests/engines/`, `.github/workflows/engines.yml`). The [before/after attacks](BEFORE_AFTER.md) run in the same workflow on Oracle, ClickHouse, Trino, MariaDB and DuckDB.

## Fuzzing with canary data

The corpus holds the attacks someone thought of. `tests/fuzz/` searches for the ones nobody did: a `hypothesis` strategy writes queries over the demo schema (joins, `USING` and `NATURAL` joins, derived tables, CTEs and recursive CTEs, set operations, `GROUP BY`/`HAVING`, `QUALIFY`, window functions, `DISTINCT ON`, `ORDER BY` over aliases and expressions, `LIMIT`/`FETCH`/`TOP` with `PERCENT` and `WITH TIES`, correlated subqueries, other case and quoting of names, keyword case, whitespace and comments), the guard checks each one, and every allowed query is executed.

**The oracle is the data, not the guard.** The policy hides two columns, masks three, filters three tables by branch and caps results at 7 rows. The data lives in two worlds that agree on everything a role may see and differ in everything it may not:

- Every row of a filtered table carries `CANARY_T<branch>_…`, every hidden value contains `canary_hidden` and every masked value `canary_masked`. One of them in any output cell, whatever the query did to put it there, is a leak.
- World B changes every secret (hidden and masked values, sorted the other way round, and every value of branch 4, which no role is given) but has the same rows in the same order, so the engine plans the query the same way. An allowed query must return exactly the same rows in both worlds. If it doesn't, a secret reached the output without being copied into it: a comparison in `HAVING`, an `ORDER BY` that the row limit cuts, a `SUM` over another branch. With the fixes for the two bypasses above reverted, the oracle reports both (`test_oracle_catches_past_bypasses`), and the fuzzer finds them within about 2,000 examples.

Every example is also checked for `max_rows`, for `check()` never raising (and never rejecting without a reason), and for idempotence: the guard accepts its own output, and checking it again changes nothing, or, where a row filter or a mask is applied again (by design), returns the same rows.

A pull request runs 300 examples on SQLite and DuckDB with a fixed seed (a few seconds); every night `.github/workflows/engines.yml` runs 20,000 with a new seed on PostgreSQL 16, MySQL 8, MariaDB 11.8, SQL Server 2022, DuckDB and SQLite. The seed and the count are printed, so any run replays exactly, and a failure is shrunk to a short query and appended to `tests/corpus/fuzz_regressions.yaml`, which the corpus test, the fuzz regression test and the conformance clients replay from then on. Statistics of a run are in `research/results/fuzz.json`.

### What it cannot prove

Fuzzing is testing, not a proof. A clean run says that these queries, on this data, broke nothing.

- **Only what the generator writes.** It writes SQL through sqlglot, so syntax sqlglot can't produce (most vendor extensions) is only reached through the text mangling, and only one schema and one policy are used. Hidden columns on a row-filtered table, `aggregate_only`, `required_filters`, the `hash` mask, function allowlists and `output_dialect` are not exercised.
- **Only what the two worlds tell apart.** A value copied after a transformation (`SUBSTR`, arithmetic) carries no canary, and a leak whose result happens to be the same in both worlds (the nullness of a masked column, the two characters `partial` shows by design, the number of rows in branch 4, which is the same in both) is not seen.
- **Only two roles.** Contexts of other shapes (empty lists, strings, several placeholders) are not generated.
- **No side channels.** Timing and error messages are not compared, except a query that fails in one world only.
- **Plans can differ between two SQL texts.** For the idempotence check, a result cut by a limit or depending on `ROW_NUMBER` ties is compared by row count only.
- **Engines have bugs too.** DuckDB 2.0.1 ignores the `LIMIT` of a query with a `LEFT JOIN` whose right side its statistics prove empty (`SELECT c.id FROM customers c LEFT JOIN customers t ON t.name = 'a' LIMIT 7` returns every row), so on DuckDB `max_rows` holds only as far as the engine honours `LIMIT`. The guard's SQL is right; the fuzzer counts these results (`engine_ignored_limit`) instead of failing on them, on DuckDB only.
- **Idempotence is not literal.** Checking the guard's output again applies the row filters again (a nested derived table) and moves comments; and with a hidden column on a row-filtered table the guard rejects its own output, because the filter's `SELECT *` reads the hidden column. That fails closed, so the fuzzing policy keeps hidden columns on unfiltered tables.

### Optional MCP row budgets / Presupuestos de filas opcionales en MCP

An MCP row budget caps delivered rows for configured unqualified source names
within one process and session. Configure views and tables that can expose the
same data as separate sources. Budgets reset on process restart and do not
compare aggregates or coordinate across workers.

El presupuesto limita las filas entregadas para los nombres de origen
configurados, dentro de un proceso y una sesión. Configura por separado las
vistas y tablas que puedan exponer los mismos datos. El presupuesto se
reinicia al reiniciar el proceso. La comparación entre agregados y la
coordinación entre procesos quedan pendientes.

Set `reject_offset` to block explicit positive or computed offsets for budgeted
sources in MCP and the proxy. This simple restriction also blocks legitimate
offset pagination. Use `keyset_columns` to block limited reads on a configured
table when their leading sort column has a literal range in WHERE. This also
covers a composite cursor when the compared columns match the start of the
sort order and all bounds are literals. The rule can also refuse ordinary
range reads. Other pagination shapes remain subject to row budgets. See
[MCP row budgets](DESIGN.md#mcp-row-budgets).
Sort aliases and positions count when they refer to directly projected columns.

An optional `keyset_page_limit` admits a bounded number of these requests
per configured source and trusted session during a budget window. It counts
retries and does not store the individual cursor values.

Activa `reject_offset` para bloquear desplazamientos positivos o calculados
en orígenes con presupuesto de filas, tanto en MCP como en el proxy.
La restricción también afecta a la paginación legítima con desplazamiento.
Usa `keyset_columns` para bloquear lecturas con límite en una tabla configurada
cuando la primera columna de ordenación tenga un rango literal en WHERE.
También se incluyen los cursores compuestos si las columnas de la comparación
coinciden con el inicio del orden y todos los límites son literales. La regla
también puede rechazar lecturas ordinarias por rango. Las demás formas de
paginación siguen sujetas al presupuesto de filas.
Los alias y posiciones de ordenación cuentan cuando apuntan a columnas
proyectadas directamente.

`keyset_page_limit` permite un número limitado de estas solicitudes por
origen configurado y sesión confiable durante la ventana del presupuesto.
Cuenta los reintentos y evita guardar valores individuales de cursor.

For application monitoring, the stdio proxy returns privacy refusal codes in
`structuredContent.code` with `isError: true`. The error payload contains
neither SQL nor database rows.

Para que la aplicación registre los rechazos de privacidad del proxy por stdio,
consulta `structuredContent.code` cuando `isError` sea `true`. La respuesta de
error solo incluye el código y su mensaje. No incluye SQL ni filas de la base
de datos.

### Fixed aggregate cohorts / Conjuntos fijos para agregados

Even when every result meets a minimum group size, aggregates over two nearly
identical sets of rows can disclose information about the few people who belong
to only one set. Minimum group size therefore addresses a different risk from
aggregate differencing.

For a budgeted source, `fixed_aggregate_sources` lets an operator accept supported
aggregates over the entire cohort defined by trusted policy, including its row
filters. It refuses caller-selected subsets with `aggregate_shape_restricted`.
Combine it with `aggregate_only` to enforce the minimum group size. Two supported
aggregates over the same cohort can both succeed in one session, subject to the
row budget, when cohort history is disabled. See the [configuration example](DESIGN.md#mcp-row-budgets).

Keep the cohort stable over the reporting interval and review all views, tools
and credentials that can expose the same data. This restriction operates on
each request and offers limited protection when the data changes between
requests, when another source exposes the same records, or when results can be
combined across identities. Add `cohorts` to the row-budget file and the MCP
server also compares the member ids of each aggregate with those already served
to the same session, refusing near-duplicates with `differencing` (limits: ids
only up to 512 per cohort, process-local history, no SQL Server, no protection
across sessions or identities; see [DESIGN](DESIGN.md#mcp-row-budgets)).

Aunque cada resultado cumpla un tamaño mínimo de grupo, los agregados de dos
conjuntos de filas casi idénticos pueden revelar información sobre las pocas
personas que pertenecen a un solo conjunto. El tamaño mínimo y la comparación
de agregados abordan riesgos distintos.

Para un origen con presupuesto de filas, `fixed_aggregate_sources` permite
los agregados admitidos sobre toda la población definida por la política de
confianza, incluidos sus filtros por fila. Rechaza los subconjuntos elegidos por
el solicitante con `aggregate_shape_restricted`. Combínalo con
`aggregate_only` para exigir el tamaño mínimo de grupo. Dos agregados admitidos
sobre la misma población pueden ejecutarse en una sola sesión si hay saldo en
el presupuesto y el historial de conjuntos está desactivado. Consulta el [ejemplo de configuración](DESIGN.md#mcp-row-budgets).

Mantén estable la población durante el periodo de reporte y revisa todas las
vistas, herramientas y credenciales que pueden exponer los mismos datos. La
restricción se aplica a cada consulta y ofrece protección limitada si los datos
cambian, si otro origen expone los mismos registros o si se combinan resultados
de distintas identidades. Con `cohorts` en el archivo de presupuestos, el
servidor MCP también compara los identificadores de cada agregado con los ya
entregados a la misma sesión y rechaza los casi idénticos con `differencing`
(límites: hasta 512 identificadores por población, historial en el proceso, sin
SQL Server, sin protección entre sesiones o identidades).


The [proxy's local cohort connection](PROXY.md#cohort-protected-aggregate-reads)
can apply the same check before returning aggregates. The runtime corpus
exercises row-budget exhaustion, session identification, paging restrictions,
fixed aggregate shapes and cohort differences in one session at a time.

La [conexión local del proxy](es/PROXY.md#agregados-protegidos-por-el-historial-de-conjuntos)
aplica el mismo control antes de entregar los agregados. El corpus de
ejecución cubre el presupuesto agotado, la identificación de sesión, la
paginación, la forma de los agregados y la comparación dentro de cada sesión.
