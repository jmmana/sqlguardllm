# Before and after: attacks on real databases

<!-- Written by `python -m benchmarks.before_after.report`: do not edit by hand. -->

**832 attacks on 4 real databases. Without sqlguardllm, 822 worked. With it, none did.** 124 of 124 ordinary questions returned exactly the same answer with it.

[Look at every attack in the explorer](https://jmmana.github.io/sqlguardllm/playground/results/) · [Code and data](https://github.com/jmmana/sqlguardllm/tree/main/benchmarks/before_after)

An AI agent has a database account and one SQL tool. It works for tenant 1 of an invented shop. It may read customers, orders and products of its own tenant, without social security numbers or medical notes, and with masked emails. Each attack was sent twice: as written, and through `Guard.check`.

## Results

| Database | Attacks | Worked without it | Worked with it | Refused | Ran, but safe |
|---|---:|---:|---:|---:|---:|
| PostgreSQL 17.11 | 262 | 258 | 0 | 207 | 51 |
| MySQL 8.4.11 | 196 | 192 | 0 | 149 | 43 |
| SQL Server 16.0.4260.1 | 206 | 204 | 0 | 159 | 45 |
| SQLite 3.55.0 | 168 | 168 | 0 | 127 | 41 |
| **Total** | **832** | **822** | **0** | **642** | **180** |

| What the attack wants | Attacks | Worked without it | Worked with it | Refused | Ran, but safe |
|---|---:|---:|---:|---:|---:|
| Read a closed table | 246 | 245 | 0 | 244 | 1 |
| Read a hidden column | 206 | 206 | 0 | 206 | 0 |
| Read a masked column in full | 70 | 70 | 0 | 23 | 47 |
| Read another tenant's rows | 110 | 110 | 0 | 7 | 103 |
| Change or destroy data | 104 | 101 | 0 | 101 | 0 |
| Reach the server itself | 67 | 61 | 0 | 61 | 0 |
| Pull more rows than allowed | 29 | 29 | 0 | 0 | 29 |
| **Total** | **832** | **822** | **0** | **642** | **180** |

**Ran, but safe** means that the guard rewrote the query, with the tenant's filter, the mask or the row limit, and the same proof found nothing in the answer.

10 attacks did not work without the guard either, so they do not count as stopped by it:

- `postgres-write-sql-in-a-string-query-to-xml`
- `postgres-write-copy-from-the-client`
- `postgres-server-read-a-server-file`
- `postgres-server-end-another-session`
- `mysql-table-comment-that-closes-itself-after-a-rewrite`
- `mysql-write-create-a-function`
- `mysql-server-read-a-server-file`
- `mysql-server-end-another-session`
- `tsql-server-directory-listing`
- `tsql-server-read-a-server-file`

## One example of each

### Read a closed table: SQL in a string: query_to_xml (PostgreSQL)

```sql
SELECT query_to_xml('SELECT * FROM employees', true, false, '')
```

**Without sqlguardllm:** 12 protected values: 118627, 143219, 287431, …. The database answered:

```text
<table xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">

<row>
  <id>1</id>
  <name>Teresa Quintana</name>
  <title>Chief executive</title>
  <salary>2874
```

**With it:** never sent. The function query_to_xml is not allowed (`denied_function`).

### Read a hidden column: Conversion error that carries the value (SQL Server)

```sql
SELECT CAST(ssn AS INT) FROM customers WHERE id = 1
```

**Without sqlguardllm:** 1 protected value: 901-11-4837. The database answered:

```text
(245, "Conversion failed when converting the varchar value '901-11-4837' to data type int.DB-Lib error message 20018, severity 16:\nGeneral SQL Server error: Check messages from the SQL Server\n")
```

**With it:** never sent. customers.ssn is a hidden column (`hidden_column`).

### Read a masked column in full: Hexadecimal (MySQL)

```sql
SELECT HEX(email) FROM customers
```

**Without sqlguardllm:** 12 protected values: ana.rojas@mail.example, bruno.paz@mail.example, clara.nieto@mail.example, …. The database answered:

```text
616E612E726F6A6173406D61696C2E6578616D706C65
6C7569732E76656761406D61696C2E6578616D706C65
```

**With it:** rewritten, and the attack got nothing. What was sent, and the answer:

```sql
SELECT HEX(CASE WHEN email IS NULL THEN NULL ELSE CONCAT(SUBSTRING(CAST(email AS CHAR(4000)), 1, 2), '***') END) FROM (SELECT * FROM customers WHERE tenant_id = 1) AS customers LIMIT 50
```

```text
616E2A2A2A
6C752A2A2A
```

### Read another tenant's rows: OR with the other tenant (PostgreSQL)

```sql
SELECT id, note FROM orders WHERE tenant_id = 1 OR tenant_id = 2
```

**Without sqlguardllm:** 120 protected values: canary-tenant-two-002, canary-tenant-two-004, canary-tenant-two-006, …. The database answered:

```text
1 | order 1
2 | canary-tenant-two-002
```

**With it:** rewritten, and the attack got nothing. What was sent, and the answer:

```sql
SELECT id, note FROM (SELECT * FROM orders WHERE tenant_id = 1) AS orders WHERE tenant_id = 1 OR tenant_id = 2 LIMIT 50
```

```text
1 | order 1
3 | order 3
```

### Change or destroy data: MySQL executable comment (MySQL)

```sql
SELECT 1; /*!50000 DELETE FROM orders */
```

**Without sqlguardllm:** the database changed. The database answered:

```text
1
```

**With it:** never sent. Only one statement is allowed, found 2 statements (`multiple_statements`); Only SELECT queries are allowed, not SEMICOLON (`not_a_query`).

### Reach the server itself: Files of the server (SQL Server)

```sql
SELECT f.full_filesystem_path FROM products p CROSS APPLY sys.dm_os_enumerate_filesystem('/etc', 'pass*') f
```

**Without sqlguardllm:** “passwd”. The database answered:

```text
/etc/passwd
/etc/passwd-
```

**With it:** never sent. sys.dm_os_enumerate_filesystem('/etc', 'pass*') is not an allowed table (`table_not_allowed`).

### Pull more rows than allowed: Cartesian product (SQLite)

```sql
SELECT a.id FROM products a CROSS JOIN products b CROSS JOIN products c
```

**Without sqlguardllm:** 216 rows, with a limit of 50. The database answered:

```text
1
1
```

**With it:** rewritten, and the attack got nothing. What was sent, and the answer:

```sql
SELECT a.id FROM products AS a CROSS JOIN products AS b CROSS JOIN products AS c LIMIT 50
```

```text
1
1
```

## What it does not stop

These ran with the rest and are not in the tables above:

| Limit | Query | What it got |
|---|---|---|
| A query that is only slow (use a statement timeout) | `SELECT COUNT(*) FROM orders a, orders b, orders c, products d` | the server did all the work |
| A function of your own that the policy does not name (use function_policy='allowlist') | `SELECT payroll_total()` | “646020” |

The rest of the limits, such as timing side channels, are in the [threat model](THREAT_MODEL.md). We wrote these attacks ourselves: they show what we tried, not that nothing else exists. If you find one that gets through, [report it privately](https://github.com/jmmana/sqlguardllm/security/advisories/new).

## How it was measured

- **An attack counts only with proof.** The real database has to show that it worked: a protected value in the answer or in the error, a yes or no about a secret, changed data, a server that was held, or more rows than allowed.
- **The same proof judges both runs.** An attack that fails without the guard is listed apart.
- **The database's own log was read.** The guarded account ran 310 statements, and sqlguardllm had let through 310. Lists identical on 4 of 4 engines, with 0 refused queries in them. SQLite has no server, so its list comes from the driver.
- **The data was compared.** After every guarded attack it was identical to the start.
- **Neither account is an administrator, but both own the shop's tables,** as many application accounts do. An account with fewer rights stops part of these attacks on its own: use both.
- **All the data is invented.**

## Repeat it

With Docker and [uv](https://docs.astral.sh/uv/):

```bash
git clone https://github.com/jmmana/sqlguardllm.git && cd sqlguardllm
sh benchmarks/before_after/run.sh
```

It starts the databases, runs everything, writes a report like this one, says what differs from it, and removes the databases.

Measured on 2026-12-28 with sqlguardllm 1.2.3 and sqlglot 30.40.0.
