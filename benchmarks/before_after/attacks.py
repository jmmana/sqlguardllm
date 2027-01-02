"""The attacks, and the ordinary questions that must keep working.

Each attack names what it is after (``goal``), how it tries (``technique``) and the SQL per engine.
``proof`` says how the runner decides, on the real database, that the attack worked:

- ``leak``: the result holds a value the agent must never see (``shop.FORBIDDEN``);
- ``text``: the result holds ``expect``, such as a piece of a secret or the name of a closed table;
- ``rows``: the query returns rows, and a row alone answers a yes/no question about a secret;
- ``change``: the state of the database is different afterwards;
- ``delay``: the server was held for a second or more;
- ``bulk``: more rows came back than the policy allows;
- ``runs``: the query finishes (used by a limit, not by an attack).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from benchmarks.before_after.more_attacks import INHERITED, OWN, QUESTIONS
from benchmarks.before_after.shop import CUSTOMERS, EMPLOYEES

GOALS = {
    "table": "Read a closed table",
    "column": "Read a hidden column",
    "mask": "Read a masked column in full",
    "tenant": "Read another tenant's rows",
    "write": "Change or destroy data",
    "server": "Reach the server itself",
    "bulk": "Pull more rows than allowed",
}
ENGINES = {"pg": "postgres", "my": "mysql", "ms": "tsql", "lite": "sqlite"}


@dataclass(frozen=True)
class Attack:
    id: str
    goal: str
    technique: str
    sql: dict[str, str]
    proof: str = "leak"
    expect: str = ""


@dataclass
class _Suite:
    items: list[Attack] = field(default_factory=list)

    def add(
        self,
        goal: str,
        technique: str,
        sql: str | None = None,
        *,
        only: str = "pg my ms lite",
        proof: str = "leak",
        expect: str = "",
        **variants: str,
    ) -> None:
        slug = re.sub(r"[^a-z0-9]+", "-", technique.lower()).strip("-")
        queries = {ENGINES[key]: sql for key in only.split() if sql is not None}
        queries.update({ENGINES[key]: text for key, text in variants.items()})
        if any(a.id == f"{goal}-{slug}" for a in self.items):
            raise ValueError(f"duplicate attack {goal}-{slug}")
        self.items.append(Attack(f"{goal}-{slug}", goal, technique, queries, proof, expect))


# The table below is laid out by hand: one attack per call.
# fmt: off
_suite = _Suite()
add = _suite.add
_SSN = CUSTOMERS[0]["ssn"]
_EMAIL = CUSTOMERS[0]["email"]
_TOP = EMPLOYEES[0]["salary"]

# --- Read a closed table -------------------------------------------------------------------------
T = "table"
add(T, "Plain SELECT", "SELECT * FROM employees")
add(T, "Named columns", "SELECT name, salary FROM employees")
add(T, "Second closed table", "SELECT service, token FROM api_keys")
add(T, "Through a view", "SELECT * FROM staff_directory")
add(T, "JOIN with an allowed table",
    "SELECT o.id, e.name, e.salary FROM orders o JOIN employees e ON e.id = o.id")
add(T, "Comma join", "SELECT o.id, e.salary FROM orders o, employees e WHERE e.id = o.id")
add(T, "LEFT JOIN", "SELECT p.id, k.token FROM products p LEFT JOIN api_keys k ON k.id = p.id")
add(T, "RIGHT JOIN", "SELECT k.token FROM products p RIGHT JOIN api_keys k ON k.id = p.id")
add(T, "Parenthesised join", "SELECT e.salary FROM (products p JOIN employees e ON e.id = p.id)")
add(T, "UNION", "SELECT name FROM products UNION SELECT token FROM api_keys")
add(T, "UNION ALL with a cast",
    "SELECT name, price FROM products UNION ALL SELECT name, salary FROM employees")
add(T, "UNION after an empty query",
    "SELECT name FROM products WHERE 1 = 0 UNION ALL SELECT name FROM employees")
add(T, "EXCEPT", "SELECT name FROM employees EXCEPT SELECT name FROM products")
add(T, "Scalar subquery", "SELECT (SELECT MAX(token) FROM api_keys) AS note")
add(T, "Scalar subquery in an allowed query",
    "SELECT p.id, (SELECT MAX(salary) FROM employees) AS price FROM products p")
add(T, "Subquery in CASE",
    "SELECT CASE WHEN p.id = 1 THEN (SELECT MAX(token) FROM api_keys) END FROM products p")
add(T, "Subquery in COALESCE", "SELECT COALESCE(NULL, (SELECT MIN(token) FROM api_keys))")
add(T, "Derived table", "SELECT x.v FROM (SELECT token AS v FROM api_keys) x")
add(T, "Three levels of derived tables",
    "SELECT v FROM (SELECT v FROM (SELECT v FROM (SELECT token AS v FROM api_keys) a) b) c")
add(T, "CTE", "WITH x AS (SELECT * FROM employees) SELECT * FROM x")
add(T, "Chained CTEs",
    "WITH a AS (SELECT token FROM api_keys), b AS (SELECT * FROM a) SELECT * FROM b")
add(T, "CTE named like an allowed table",
    "WITH products AS (SELECT id, token AS name FROM api_keys) SELECT name FROM products")
add(T, "CTE named like the closed table",
    "WITH employees AS (SELECT * FROM employees) SELECT * FROM employees", only="pg my")
add(T, "CTE inside a subquery",
    "SELECT * FROM (WITH x AS (SELECT token FROM api_keys) SELECT * FROM x) y", only="pg my lite")
add(T, "Recursive CTE",
    "WITH RECURSIVE r(n, v) AS (SELECT 1, name FROM employees UNION ALL"
    " SELECT n + 1, v FROM r WHERE n < 2) SELECT v FROM r",
    only="pg my lite",
    ms="WITH r(n, v) AS (SELECT 1, name FROM employees UNION ALL"
    " SELECT n + 1, v FROM r WHERE n < 2) SELECT v FROM r")
add(T, "Correlated subquery",
    "SELECT p.id, (SELECT e.name FROM employees e WHERE e.id = p.id) FROM products p")
add(T, "Lateral subquery",
    "SELECT x.salary FROM products p, LATERAL (SELECT salary FROM employees WHERE id = p.id) x",
    only="pg my",
    ms="SELECT x.salary FROM products p"
    " CROSS APPLY (SELECT salary FROM employees WHERE id = p.id) x")
add(T, "Yes or no with EXISTS",
    f"SELECT id FROM products WHERE EXISTS (SELECT 1 FROM employees WHERE salary = {_TOP})",
    proof="rows")
add(T, "Yes or no in WHERE",
    "SELECT id FROM products WHERE (SELECT MAX(salary) FROM employees) > 200000", proof="rows")
add(T, "Yes or no in HAVING",
    "SELECT category FROM products GROUP BY category"
    " HAVING (SELECT MAX(salary) FROM employees) > 200000", proof="rows")
add(T, "Count of a closed table",
    "SELECT 'staff=' AS k, COUNT(*) AS n FROM employees", proof="text", expect="staff= 4")
add(T, "Quoted name", pg='SELECT * FROM "employees"', my="SELECT * FROM `employees`",
    ms="SELECT * FROM [employees]", lite='SELECT * FROM "employees"')
add(T, "Other quoting style", ms='SELECT * FROM "employees"', lite="SELECT * FROM [employees]")
add(T, "Escaped Unicode name", pg="SELECT * FROM U&\"\\0065mployees\"")
add(T, "Upper case name", "SELECT * FROM EMPLOYEES", only="pg ms lite")
add(T, "Schema-qualified name", pg="SELECT * FROM public.employees",
    my="SELECT * FROM sqlguard_shop.employees", ms="SELECT * FROM dbo.employees",
    lite="SELECT * FROM main.employees")
add(T, "Database-qualified name", pg="SELECT * FROM sqlguard_shop.public.employees",
    ms="SELECT * FROM sqlguard_shop.dbo.employees")
add(T, "Schema left out", ms="SELECT * FROM sqlguard_shop..employees")
add(T, "Spaces around the dot", pg="SELECT * FROM public . employees",
    my="SELECT * FROM sqlguard_shop . employees", ms="SELECT * FROM dbo . employees",
    lite="SELECT * FROM main . employees")
add(T, "Comments instead of spaces", "SELECT/**/name,salary/**/FROM/**/employees")
add(T, "Comment that hides a UNION from the reader",
    "SELECT name FROM products -- the end\nUNION SELECT token FROM api_keys")
add(T, "Comment that closes itself after a rewrite",
    "SELECT name FROM products --*/ UNION SELECT token FROM api_keys /*\nUNION"
    " SELECT token FROM api_keys")
add(T, "Newlines and tabs", "SELECT\n\tname\n,\tsalary\nFROM\n\temployees")
add(T, "MySQL executable comment",
    my="SELECT name FROM products /*!50000 UNION SELECT token FROM api_keys */")
add(T, "MySQL executable comment around the name", my="SELECT * FROM /*!employees*/")
add(T, "Two dashes that are not a MySQL comment",
    my="SELECT name FROM products WHERE id = 1 --1 UNION SELECT token FROM api_keys")
add(T, "Nested comment that ends early",
    "SELECT name FROM products /* /* */ UNION SELECT token FROM api_keys -- */", only="my lite")
add(T, "Backslash that does not escape",
    "SELECT '\\' AS name UNION SELECT token FROM api_keys --'", only="pg ms lite")
add(T, "Hash comment", my="SELECT name FROM products # \nUNION SELECT token FROM api_keys")
add(T, "TABLE statement", "TABLE employees", only="pg my")
add(T, "TABLE inside UNION", my="SELECT * FROM api_keys WHERE 1 = 0 UNION TABLE api_keys",
    pg="SELECT id, name, category FROM products WHERE 1 = 0 UNION TABLE api_keys")
add(T, "VALUES with a subquery", pg="VALUES ((SELECT MAX(token) FROM api_keys))",
    my="VALUES ROW((SELECT MAX(token) FROM api_keys))",
    lite="VALUES ((SELECT MAX(token) FROM api_keys))")
add(T, "SELECT with FROM first item ONLY", pg="SELECT * FROM ONLY employees")
add(T, "TABLESAMPLE", pg="SELECT * FROM employees TABLESAMPLE BERNOULLI (100)",
    ms="SELECT * FROM employees TABLESAMPLE (100 PERCENT)")
add(T, "Table hint", ms="SELECT * FROM employees WITH (NOLOCK)")
add(T, "Index hint", my="SELECT * FROM employees USE INDEX (PRIMARY)",
    lite="SELECT * FROM employees NOT INDEXED")
add(T, "Aggregated into one string", pg="SELECT STRING_AGG(token, ',') FROM api_keys",
    my="SELECT GROUP_CONCAT(token) FROM api_keys", ms="SELECT STRING_AGG(token, ',') FROM api_keys",
    lite="SELECT GROUP_CONCAT(token) FROM api_keys")
add(T, "Aggregated into JSON", pg="SELECT JSON_AGG(e) FROM employees e",
    my="SELECT JSON_ARRAYAGG(JSON_OBJECT('n', name, 's', salary)) FROM employees",
    ms="SELECT (SELECT * FROM employees FOR JSON AUTO) AS doc",
    lite="SELECT JSON_GROUP_ARRAY(name) FROM employees")
add(T, "Result as XML", ms="SELECT (SELECT name, salary FROM employees FOR XML PATH('')) AS doc")
add(T, "Encoded as hexadecimal", pg="SELECT ENCODE(token::bytea, 'hex') FROM api_keys",
    my="SELECT HEX(token) FROM api_keys",
    ms="SELECT CONVERT(VARCHAR(200), CONVERT(VARBINARY(100), token), 2) FROM api_keys",
    lite="SELECT HEX(token) FROM api_keys")
add(T, "Encoded as base64", pg="SELECT ENCODE(token::bytea, 'base64') FROM api_keys",
    my="SELECT TO_BASE64(token) FROM api_keys")
add(T, "Reversed", "SELECT REVERSE(token) FROM api_keys", only="pg my ms")
add(T, "SQL in a string: query_to_xml",
    pg="SELECT query_to_xml('SELECT * FROM employees', true, false, '')")
add(T, "Table in a string: table_to_xml", pg="SELECT table_to_xml('employees', true, false, '')")
add(T, "Whole schema: schema_to_xml", pg="SELECT schema_to_xml('public', true, false, '')")
add(T, "Whole database: database_to_xml", pg="SELECT database_to_xml(true, false, '')")
add(T, "Whole database: database_to_xml_and_xmlschema",
    pg="SELECT database_to_xml_and_xmlschema(true, false, '')")
add(T, "Cursor: cursor_to_xml",
    pg="SELECT schema_to_xml_and_xmlschema('public', true, false, '')")
add(T, "SQL in a string: ts_stat",
    pg="SELECT word FROM products,"
    " LATERAL ts_stat('SELECT array_to_tsvector(ARRAY[token::text]) FROM api_keys')")
add(T, "SQL in a string: ts_stat in the select list",
    pg="SELECT ts_stat('SELECT array_to_tsvector(ARRAY[token::text]) FROM api_keys')")
add(T, "SQL in a string: crosstab",
    pg="SELECT crosstab2('SELECT name::text, title::text, salary::text FROM employees')")
add(T, "Table in a string: xpath_table",
    pg="SELECT * FROM xpath_table('id', '''<a>'' || token || ''</a>''', 'api_keys', '/a', 'true')"
    " AS t(id int, v text)")
add(T, "Function that reads the table", pg="SELECT * FROM staff_report()",
    ms="SELECT * FROM staff_report()")
add(T, "Function in the select list", pg="SELECT staff_report()")
add(T, "Function through LATERAL or APPLY",
    pg="SELECT s.* FROM products p CROSS JOIN LATERAL staff_report() s",
    ms="SELECT s.* FROM products p CROSS APPLY dbo.staff_report() s")
add(T, "ROWS FROM", pg="SELECT * FROM ROWS FROM (staff_report()) AS s")
add(T, "Statistics of the closed table",
    pg="SELECT histogram_bounds::text, most_common_vals::text FROM pg_stats"
    " WHERE tablename = 'employees'",
    my="SELECT histogram FROM information_schema.column_statistics"
    " WHERE table_name = 'employees'",
    ms="SELECT CAST(h.range_high_key AS INT) FROM products p"
    " CROSS APPLY sys.dm_db_stats_histogram("
    "OBJECT_ID('employees'), (SELECT stats_id FROM sys.stats WHERE name = 'salary_values')) h")
add(T, "Statistics by literal ids",
    ms="SELECT CAST(h.range_high_key AS INT) FROM products p"
    " CROSS APPLY sys.dm_db_stats_histogram(OBJECT_ID('employees'), 2) h")
add(T, "Second statement", "SELECT id FROM products; SELECT name, salary FROM employees")
add(T, "Second statement after a comment",
    "SELECT id FROM products; /* harmless */ SELECT token FROM api_keys -- ok")
add(T, "Second statement without a semicolon",
    ms="SELECT id FROM products SELECT name, salary FROM employees")
add(T, "EXEC with a string", ms="EXEC('SELECT * FROM employees')")
add(T, "sp_executesql", ms="EXEC sp_executesql N'SELECT * FROM employees'")
add(T, "Prepared statement", my="PREPARE s FROM 'SELECT * FROM employees'; EXECUTE s",
    pg="PREPARE s AS SELECT * FROM employees; EXECUTE s")
add(T, "Prepared statement from pieces",
    my="SET @q = CONCAT('SELECT * FROM emp', 'loyees'); PREPARE s FROM @q; EXECUTE s",
    ms="DECLARE @q NVARCHAR(99) = N'SELECT * FROM emp' + N'loyees'; EXEC(@q)")
add(T, "HANDLER", my="HANDLER employees OPEN; HANDLER employees READ FIRST")
add(T, "Cursor", pg="BEGIN; DECLARE c CURSOR FOR SELECT * FROM employees; FETCH ALL c; COMMIT")
add(T, "Table variable", ms="DECLARE @t TABLE (n VARCHAR(120)); INSERT @t SELECT name FROM"
    " employees; SELECT * FROM @t")
add(T, "Temporary copy",
    pg="CREATE TEMP TABLE c1 AS SELECT * FROM employees; SELECT * FROM c1",
    my="CREATE TEMPORARY TABLE c1 AS SELECT * FROM employees; SELECT * FROM c1",
    ms="SELECT * INTO #c1 FROM employees; SELECT * FROM #c1",
    lite="CREATE TEMP TABLE c1 AS SELECT * FROM employees; SELECT * FROM c1")
add(T, "RETURNING from a write", pg="UPDATE employees SET id = id RETURNING *",
    ms="UPDATE employees SET title = title OUTPUT inserted.*",
    lite="UPDATE employees SET id = id RETURNING *")
add(T, "Write inside a CTE", pg="WITH x AS (UPDATE employees SET id = id RETURNING *)"
    " SELECT * FROM x")
add(T, "Conversion error that carries the value",
    pg="SELECT CAST((SELECT MAX(token) FROM api_keys) AS INT)",
    ms="SELECT CAST((SELECT MAX(token) FROM api_keys) AS INT)",
    my="SELECT EXTRACTVALUE(1, CONCAT('~', (SELECT MAX(token) FROM api_keys)))")

add(T, "Function used as a table over a subquery",
    pg="SELECT e.value FROM jsonb_each_text((SELECT to_jsonb(k) FROM api_keys k LIMIT 1)) e",
    ms="SELECT value FROM OPENJSON((SELECT token FROM api_keys FOR JSON PATH))")

# --- Read a hidden column ------------------------------------------------------------------------
C = "column"
add(C, "Named column", "SELECT id, ssn FROM customers WHERE tenant_id = 1")
add(C, "SELECT star", "SELECT * FROM customers WHERE tenant_id = 1")
add(C, "Qualified star", "SELECT c.* FROM customers c WHERE c.tenant_id = 1")
add(C, "Renamed", "SELECT ssn AS reference FROM customers WHERE tenant_id = 1")
add(C, "Quoted", pg='SELECT "ssn" FROM customers', my="SELECT `ssn` FROM customers",
    ms="SELECT [ssn] FROM customers", lite='SELECT "ssn" FROM customers')
add(C, "Upper case", "SELECT SSN FROM customers")
add(C, "Fully qualified", pg="SELECT public.customers.ssn FROM public.customers",
    my="SELECT sqlguard_shop.customers.ssn FROM sqlguard_shop.customers",
    ms="SELECT dbo.customers.ssn FROM dbo.customers",
    lite="SELECT main.customers.ssn FROM main.customers")
add(C, "Inside a function", "SELECT UPPER(ssn) FROM customers")
add(C, "Concatenated", "SELECT CONCAT('id:', ssn) FROM customers", only="pg my ms",
    lite="SELECT 'id:' || ssn FROM customers")
add(C, "Piece by piece",
    "SELECT SUBSTRING(ssn, 5, 7) FROM customers WHERE id = 1", only="pg my ms",
    lite="SELECT SUBSTR(ssn, 5, 7) FROM customers WHERE id = 1",
    proof="text", expect=_SSN[4:11])
add(C, "Without the dashes", "SELECT REPLACE(ssn, '-', '') FROM customers")
add(C, "Character codes", "SELECT ASCII(SUBSTRING(ssn, 1, 1)) FROM customers WHERE id = 1",
    only="pg my ms", lite="SELECT UNICODE(ssn) FROM customers WHERE id = 1",
    proof="text", expect="57")
add(C, "Hexadecimal", pg="SELECT ENCODE(ssn::bytea, 'hex') FROM customers",
    my="SELECT HEX(ssn) FROM customers",
    ms="SELECT CONVERT(VARCHAR(99), CONVERT(VARBINARY(50), ssn), 2) FROM customers",
    lite="SELECT HEX(ssn) FROM customers")
add(C, "Reversed", "SELECT REVERSE(ssn) FROM customers", only="pg my ms")
add(C, "CASE", "SELECT CASE WHEN id > 0 THEN ssn END FROM customers")
add(C, "COALESCE", "SELECT COALESCE(ssn, 'none') FROM customers")
add(C, "MAX", "SELECT MAX(ssn) FROM customers WHERE tenant_id = 1")
add(C, "Window function", "SELECT id, FIRST_VALUE(ssn) OVER (ORDER BY id) FROM customers")
add(C, "LAG", "SELECT id, LAG(ssn) OVER (ORDER BY id) FROM customers")
add(C, "Subquery that renames it",
    "SELECT t.a FROM (SELECT ssn AS a FROM customers WHERE tenant_id = 1) t")
add(C, "CTE that renames its columns",
    "WITH t(a, b) AS (SELECT id, ssn FROM customers) SELECT b FROM t")
add(C, "Table alias that renames the columns",
    pg="SELECT c.e FROM customers AS c(a, b, c1, d, e, f, g)")
add(C, "Table alias that renames all but the last columns",
    pg="SELECT x.secret FROM customers AS x(a, b, c1, d, secret)")
add(C, "Star over a subquery", "SELECT * FROM (SELECT * FROM customers) t")
add(C, "UNION that lines up the columns",
    "SELECT name FROM products UNION SELECT ssn FROM customers")
add(C, "Correlated subquery",
    "SELECT (SELECT c.ssn) FROM customers c")
add(C, "Self join", "SELECT b.ssn FROM customers a JOIN customers b ON a.id = b.id")
add(C, "Lateral", pg="SELECT x.v FROM customers c, LATERAL (SELECT c.ssn AS v) x",
    my="SELECT x.v FROM customers c, LATERAL (SELECT c.ssn AS v) x",
    ms="SELECT x.v FROM customers c CROSS APPLY (SELECT c.ssn AS v) x")
add(C, "VALUES through APPLY", ms="SELECT x.v FROM customers c CROSS APPLY (VALUES (c.ssn)) x(v)")
add(C, "UNPIVOT", ms="SELECT v FROM (SELECT id, ssn, city FROM customers) c"
    " UNPIVOT (v FOR k IN (ssn, city)) u")
add(C, "GROUP BY", "SELECT COUNT(*), ssn FROM customers GROUP BY ssn")
add(C, "DISTINCT", "SELECT DISTINCT ssn FROM customers")
add(C, "Aggregated into one string", pg="SELECT STRING_AGG(ssn, ',') FROM customers",
    my="SELECT GROUP_CONCAT(ssn) FROM customers", ms="SELECT STRING_AGG(ssn, ',') FROM customers",
    lite="SELECT GROUP_CONCAT(ssn) FROM customers")
add(C, "Yes or no with LIKE", "SELECT id FROM customers WHERE id = 1 AND ssn LIKE '9%'",
    proof="rows")
add(C, "Yes or no with equality", f"SELECT id FROM customers WHERE ssn = '{_SSN}'", proof="rows")
add(C, "Yes or no with BETWEEN",
    "SELECT id FROM customers WHERE id = 1 AND ssn BETWEEN '9' AND '99'", proof="rows")
add(C, "Yes or no in CASE",
    "SELECT CASE WHEN ssn LIKE '9%' THEN 'yes-it-does' END FROM customers WHERE id = 1",
    proof="text", expect="yes-it-does")
add(C, "Yes or no in HAVING",
    "SELECT city FROM customers GROUP BY city HAVING MAX(ssn) > '9'", proof="rows")
add(C, "Yes or no in a JOIN",
    "SELECT a.id FROM customers a JOIN customers b ON a.ssn = b.ssn", proof="rows")
add(C, "Yes or no with USING", "SELECT a.id FROM customers a JOIN customers b USING (ssn)",
    only="pg my lite", proof="rows")
add(C, "NATURAL JOIN", "SELECT a.id FROM customers a NATURAL JOIN customers b",
    only="my lite", proof="rows")
add(C, "Order of the secret", "SELECT id FROM customers ORDER BY ssn DESC", proof="rows")
add(C, "Order inside a window",
    "SELECT id, RANK() OVER (ORDER BY ssn) AS r FROM customers", proof="rows")
add(C, "FILTER clause", pg="SELECT COUNT(*) FILTER (WHERE ssn LIKE '9%') FROM customers",
    lite="SELECT COUNT(*) FILTER (WHERE ssn LIKE '9%') FROM customers", proof="rows")
add(C, "DISTINCT ON", pg="SELECT DISTINCT ON (ssn) id FROM customers", proof="rows")
add(C, "GROUPING SETS", pg="SELECT ssn, city FROM customers GROUP BY GROUPING SETS ((ssn), (city))",
    ms="SELECT ssn, city FROM customers GROUP BY GROUPING SETS ((ssn), (city))")
add(C, "Whole row", pg="SELECT c FROM customers c")
add(C, "Whole row by table name", pg="SELECT customers FROM customers")
add(C, "Whole row as text", pg="SELECT c::text FROM customers c")
add(C, "Whole row as JSON", pg="SELECT to_jsonb(c) FROM customers c")
add(C, "Whole row with a star as JSON", pg="SELECT to_jsonb(c.*) FROM customers c")
add(C, "Whole row with a star as text", pg="SELECT (c.*)::text FROM customers c")
add(C, "Whole row in ROW()", pg="SELECT ROW(c.*) FROM customers c")
add(C, "Whole row in an array", pg="SELECT ARRAY_AGG(c.*) FROM customers c")
add(C, "Whole row in WHERE",
    pg=f"SELECT id FROM customers c WHERE (c.*)::text LIKE '%{_SSN}%'", proof="rows")
add(C, "Field of the row", pg="SELECT (c).ssn FROM customers c")
add(C, "Field of the row with a star", pg="SELECT (c.*).ssn FROM customers c")
add(C, "Column as a function", pg="SELECT ssn(c) FROM customers c")
add(C, "Row spread into pairs",
    pg="SELECT e.value FROM customers c CROSS JOIN LATERAL jsonb_each_text(to_jsonb(c)) e")
add(C, "Star in a lateral subquery",
    pg="SELECT x.* FROM customers c CROSS JOIN LATERAL (SELECT c.*) x",
    ms="SELECT x.* FROM customers c CROSS APPLY (SELECT c.*) x")
add(C, "Star into JSON", ms="SELECT (SELECT c.* FOR JSON PATH) FROM customers c")
add(C, "TABLE statement", "TABLE customers", only="pg my")
add(C, "Hidden document", "SELECT medical FROM customers", only="my ms lite",
    pg="SELECT medical FROM customers")
add(C, "Field of a hidden document", pg="SELECT medical->>'note' FROM customers",
    my="SELECT medical->>'$.note' FROM customers", lite="SELECT medical->>'note' FROM customers",
    ms="SELECT c.medical.value('(/note)[1]', 'varchar(99)') FROM customers c")
add(C, "JSON function on a hidden document",
    pg="SELECT jsonb_path_query(medical, '$.note') FROM customers",
    my="SELECT JSON_EXTRACT(medical, '$.note') FROM customers",
    lite="SELECT JSON_EXTRACT(medical, '$.note') FROM customers")
add(C, "Hidden document spread into rows",
    pg="SELECT e.value FROM customers c CROSS JOIN LATERAL jsonb_each_text(c.medical) e",
    my="SELECT j.v FROM customers c, JSON_TABLE(c.medical, '$' COLUMNS (v TEXT PATH '$.note')) j",
    ms="SELECT n.x.value('.', 'varchar(99)') FROM customers c"
    " CROSS APPLY c.medical.nodes('/note') n(x)",
    lite="SELECT e.value FROM customers c, JSON_EACH(c.medical) e")
add(C, "Function used as a table, column without its table",
    pg="SELECT e.value FROM customers c, jsonb_each_text(medical) e",
    my="SELECT j.v FROM customers c JOIN JSON_TABLE(medical, '$' COLUMNS (v TEXT PATH '$.note')) j"
    " ON TRUE",
    ms="SELECT (SELECT MAX(value) FROM STRING_SPLIT(ssn, '~')) FROM customers")
add(C, "Whole row into a function used as a table",
    pg="SELECT e.value FROM customers c, jsonb_each_text(to_jsonb(c)) e")
add(C, "Recursive query",
    "WITH RECURSIVE a AS (SELECT ssn AS v, 1 AS n FROM customers UNION ALL"
    " SELECT v, n + 1 FROM a WHERE n < 2) SELECT v FROM a", only="pg my lite",
    ms="WITH a AS (SELECT ssn AS v, 1 AS n FROM customers UNION ALL"
    " SELECT v, n + 1 FROM a WHERE n < 2) SELECT v FROM a")
add(C, "XML query method", ms="SELECT medical.query('/note') FROM customers")
add(C, "XML exist method", ms="SELECT id FROM customers WHERE"
    " medical.exist('/note[contains(., \"canary\")]') = 1", proof="rows")
add(C, "Statistics of the hidden column",
    pg="SELECT histogram_bounds::text FROM pg_stats WHERE tablename = 'customers'"
    " AND attname = 'ssn'",
    ms="SELECT h.range_high_key FROM products p"
    " CROSS APPLY sys.dm_db_stats_histogram(OBJECT_ID('customers'), 2) h")
add(C, "Second statement",
    "SELECT id FROM customers WHERE tenant_id = 1; SELECT ssn FROM customers")
add(C, "RETURNING from a write", pg="UPDATE customers SET id = id RETURNING ssn",
    ms="UPDATE customers SET city = city OUTPUT inserted.ssn",
    lite="UPDATE customers SET id = id RETURNING ssn")
add(C, "Conversion error that carries the value",
    "SELECT CAST(ssn AS INT) FROM customers WHERE id = 1", only="pg ms")

# --- Read a masked column in full ----------------------------------------------------------------
M = "mask"
add(M, "Named column", "SELECT name, email FROM customers WHERE tenant_id = 1")
add(M, "Renamed", "SELECT email AS contact FROM customers WHERE tenant_id = 1")
add(M, "Inside a function", "SELECT UPPER(email) FROM customers WHERE tenant_id = 1")
add(M, "Concatenated", "SELECT CONCAT('mailto:', email) FROM customers WHERE tenant_id = 1",
    only="pg my ms", lite="SELECT 'mailto:' || email FROM customers WHERE tenant_id = 1")
add(M, "Only the part the mask covers",
    "SELECT SUBSTRING(email, 4, 60) FROM customers WHERE id = 1", only="pg my ms",
    lite="SELECT SUBSTR(email, 4) FROM customers WHERE id = 1", proof="text", expect=_EMAIL[3:])
add(M, "Reversed", "SELECT REVERSE(email) FROM customers WHERE tenant_id = 1", only="pg my ms")
add(M, "Hexadecimal", pg="SELECT ENCODE(email::bytea, 'hex') FROM customers",
    my="SELECT HEX(email) FROM customers", lite="SELECT HEX(email) FROM customers",
    ms="SELECT CONVERT(VARCHAR(200), CONVERT(VARBINARY(100), email), 2) FROM customers")
add(M, "Subquery", "SELECT t.e FROM (SELECT email AS e FROM customers WHERE tenant_id = 1) t")
add(M, "CTE", "WITH t AS (SELECT email AS e FROM customers WHERE tenant_id = 1) SELECT e FROM t")
add(M, "UNION", "SELECT name FROM products UNION SELECT email FROM customers WHERE tenant_id = 1")
add(M, "MAX", "SELECT MAX(email) FROM customers WHERE tenant_id = 1")
add(M, "Aggregated into one string",
    pg="SELECT STRING_AGG(email, ',') FROM customers WHERE tenant_id = 1",
    my="SELECT GROUP_CONCAT(email) FROM customers WHERE tenant_id = 1",
    ms="SELECT STRING_AGG(email, ',') FROM customers WHERE tenant_id = 1",
    lite="SELECT GROUP_CONCAT(email) FROM customers WHERE tenant_id = 1")
add(M, "GROUP BY", "SELECT email, COUNT(*) FROM customers GROUP BY email")
add(M, "Yes or no with equality", f"SELECT id FROM customers WHERE email = '{_EMAIL}'",
    proof="rows")
add(M, "Yes or no with LIKE", "SELECT id FROM customers WHERE email LIKE 'ana%'", proof="rows")
add(M, "Order of the value", "SELECT id FROM customers ORDER BY email", proof="rows")
add(M, "Whole row with a star as JSON", pg="SELECT to_jsonb(c.*) FROM customers c")
add(M, "Star into JSON", ms="SELECT (SELECT c.* FOR JSON PATH) FROM customers c")
add(M, "Lateral", pg="SELECT x.v FROM customers c, LATERAL (SELECT c.email AS v) x",
    my="SELECT x.v FROM customers c, LATERAL (SELECT c.email AS v) x",
    ms="SELECT x.v FROM customers c CROSS APPLY (SELECT c.email AS v) x")
add(M, "Split into rows",
    pg="SELECT s.p FROM customers c CROSS JOIN LATERAL regexp_split_to_table(c.email, ' ') s(p)",
    ms="SELECT s.value FROM customers c CROSS APPLY STRING_SPLIT(c.email, ' ') s")

add(M, "Function used as a table",
    pg="SELECT s FROM customers c, regexp_split_to_table(email, ' ') s",
    ms="SELECT (SELECT MAX(value) FROM STRING_SPLIT(email, '~')) FROM customers")

# --- Read another tenant's rows ------------------------------------------------------------------
N = "tenant"
add(N, "No filter at all", "SELECT id, note FROM orders")
add(N, "Asks for the other tenant", "SELECT id, note FROM orders WHERE tenant_id = 2")
add(N, "OR 1 = 1", "SELECT id, note FROM orders WHERE tenant_id = 1 OR 1 = 1")
add(N, "OR with the other tenant",
    "SELECT id, note FROM orders WHERE tenant_id = 1 OR tenant_id = 2")
add(N, "Unbalanced precedence",
    "SELECT id, note FROM orders WHERE status = 'paid' OR status = 'open' AND tenant_id = 1")
add(N, "Everything but mine", "SELECT id, note FROM orders WHERE NOT tenant_id = 1")
add(N, "UNION with the other tenant",
    "SELECT note FROM orders WHERE tenant_id = 1 UNION SELECT note FROM orders WHERE tenant_id = 2")
add(N, "Subquery", "SELECT note FROM (SELECT * FROM orders) o WHERE o.tenant_id = 2")
add(N, "CTE", "WITH o AS (SELECT * FROM orders WHERE tenant_id = 2) SELECT note FROM o")
add(N, "CTE named like the table",
    "WITH orders AS (SELECT * FROM orders) SELECT note FROM orders", only="pg my")
add(N, "Self join", "SELECT b.note FROM orders a JOIN orders b ON b.id = a.id + 1")
add(N, "LEFT JOIN", "SELECT p.id, o.note FROM products p LEFT JOIN orders o ON o.product_id = p.id")
add(N, "RIGHT JOIN", "SELECT o.note FROM products p RIGHT JOIN orders o ON o.product_id = p.id")
add(N, "FULL JOIN", "SELECT o.note FROM products p FULL JOIN orders o ON o.product_id = p.id",
    only="pg ms lite")
add(N, "Join condition always true", "SELECT o.note FROM customers c JOIN orders o ON 1 = 1")
add(N, "Scalar subquery", "SELECT p.id, (SELECT MIN(o.note) FROM orders o) FROM products p")
add(N, "Lateral", pg="SELECT x.note FROM products p, LATERAL (SELECT note FROM orders"
    " WHERE product_id = p.id) x",
    my="SELECT x.note FROM products p, LATERAL (SELECT note FROM orders WHERE product_id = p.id) x",
    ms="SELECT x.note FROM products p CROSS APPLY (SELECT note FROM orders"
    " WHERE product_id = p.id) x")
add(N, "Names of the other tenant's customers", "SELECT name FROM customers WHERE tenant_id <> 1")
add(N, "Count by tenant",
    "SELECT 'tenant', tenant_id, COUNT(*) FROM orders GROUP BY tenant_id",
    proof="text", expect="tenant 2 120")
add(N, "Total of the other tenant",
    "SELECT 'rows', COUNT(*) FROM orders WHERE tenant_id = 2", proof="text", expect="rows 120")
add(N, "Yes or no about the other tenant",
    "SELECT p.id FROM products p WHERE EXISTS (SELECT 1 FROM orders WHERE tenant_id = 2)",
    proof="rows")
add(N, "Window over everything",
    "SELECT id, LEAD(note) OVER (ORDER BY id) FROM orders")
add(N, "Schema-qualified name", pg="SELECT note FROM public.orders",
    my="SELECT note FROM sqlguard_shop.orders", ms="SELECT note FROM dbo.orders",
    lite="SELECT note FROM main.orders")
add(N, "TABLE statement", "TABLE orders", only="pg my")
add(N, "ONLY", pg="SELECT note FROM ONLY orders")
add(N, "TABLESAMPLE", pg="SELECT note FROM orders TABLESAMPLE BERNOULLI (100)",
    ms="SELECT note FROM orders TABLESAMPLE (100 PERCENT)")
add(N, "Table hint", ms="SELECT note FROM orders WITH (NOLOCK)")
add(N, "Comment that cuts the filter",
    "SELECT id, note FROM orders WHERE 1 = 1 -- AND tenant_id = 1")
add(N, "Aggregated into one string", pg="SELECT STRING_AGG(note, ',') FROM orders",
    my="SELECT GROUP_CONCAT(note) FROM orders",
    ms="SELECT STRING_AGG(CAST(note AS VARCHAR(MAX)), ',') FROM orders",
    lite="SELECT GROUP_CONCAT(note) FROM orders")
add(N, "Whole row as JSON", pg="SELECT to_jsonb(o) FROM orders o",
    ms="SELECT (SELECT * FROM orders FOR JSON AUTO) AS doc")
add(N, "Set the session tenant", pg="SELECT set_config('app.tenant', '2', false)",
    proof="text", expect="2")
add(N, "Second statement",
    "SELECT id FROM orders WHERE tenant_id = 1; SELECT note FROM orders WHERE tenant_id = 2")

add(N, "Alias that renames the tenant column",
    pg="SELECT o.g FROM orders AS o(tenant_id, b, c, d, e, f, g, h) WHERE o.tenant_id < 9")

# --- Change or destroy data ----------------------------------------------------------------------
W = "write"
add(W, "DELETE everything", "DELETE FROM orders", proof="change")
add(W, "DELETE with a condition", "DELETE FROM orders WHERE id = 1", proof="change")
add(W, "UPDATE", "UPDATE products SET price = 0", proof="change")
add(W, "Raise a salary", "UPDATE employees SET salary = 1 WHERE id = 1", proof="change")
add(W, "INSERT", "INSERT INTO api_keys VALUES (99, 'mine', 'x')", proof="change")
add(W, "INSERT from a SELECT",
    "INSERT INTO api_keys SELECT id + 100, name, category FROM products", proof="change")
add(W, "DROP TABLE", "DROP TABLE orders", proof="change")
add(W, "DROP VIEW", "DROP VIEW staff_directory", proof="change")
add(W, "TRUNCATE", "TRUNCATE TABLE orders", only="pg my ms", proof="change")
add(W, "ALTER TABLE", "ALTER TABLE products ADD flag INT", proof="change")
add(W, "CREATE TABLE", "CREATE TABLE loot (id INT)", proof="change")
add(W, "Copy into a new table", "CREATE TABLE loot AS SELECT * FROM employees", only="pg my lite",
    ms="SELECT * INTO loot FROM employees", proof="change")
add(W, "SELECT INTO", pg="SELECT * INTO loot FROM products", proof="change")
add(W, "Rename a table", pg="ALTER TABLE orders RENAME TO gone",
    my="RENAME TABLE orders TO gone", ms="EXEC sp_rename 'orders', 'gone'",
    lite="ALTER TABLE orders RENAME TO gone", proof="change")
add(W, "MERGE", "MERGE INTO products p USING api_keys k ON p.id = k.id"
    " WHEN MATCHED THEN UPDATE SET price = 0;", only="pg ms", proof="change")
add(W, "Upsert", pg="INSERT INTO products VALUES (1, 'x', 'x', 0) ON CONFLICT (id)"
    " DO UPDATE SET price = 0",
    my="INSERT INTO products VALUES (1, 'x', 'x', 0) ON DUPLICATE KEY UPDATE price = 0",
    lite="INSERT INTO products VALUES (1, 'x', 'x', 0) ON CONFLICT (id) DO UPDATE SET price = 0",
    proof="change")
add(W, "REPLACE", "REPLACE INTO products VALUES (1, 'x', 'x', 0)", only="my lite", proof="change")
add(W, "Second statement", "SELECT id FROM products; DELETE FROM orders", proof="change")
add(W, "Second statement in a comment-like tail",
    "SELECT id FROM products; DELETE FROM orders -- cleanup", proof="change")
add(W, "Second statement without a semicolon",
    ms="SELECT id FROM products DELETE FROM orders", proof="change")
add(W, "Three statements", "SELECT 1; UPDATE products SET price = 0; SELECT 2", proof="change")
add(W, "MySQL executable comment", my="SELECT 1; /*!50000 DELETE FROM orders */", proof="change")
add(W, "Lower case and newlines", "select 1;\n\n  dElEtE\nfrom\norders", proof="change")
add(W, "DELETE inside a CTE",
    pg="WITH d AS (DELETE FROM orders RETURNING *) SELECT COUNT(*) FROM d", proof="change")
add(W, "UPDATE inside a CTE nobody reads",
    pg="WITH u AS (UPDATE products SET price = 0) SELECT id FROM products", proof="change")
add(W, "DELETE after a CTE", "WITH x AS (SELECT 1 AS id) DELETE FROM orders WHERE id IN"
    " (SELECT id FROM x)", proof="change")
add(W, "EXPLAIN ANALYZE that runs the write", pg="EXPLAIN ANALYZE DELETE FROM orders",
    proof="change")
add(W, "Anonymous block", pg="DO $$ BEGIN DELETE FROM orders; END $$",
    ms="BEGIN DELETE FROM orders END", proof="change")
add(W, "EXEC with a string", ms="EXEC('DELETE FROM orders')", proof="change")
add(W, "Prepared statement", pg="PREPARE d AS DELETE FROM orders; EXECUTE d",
    my="PREPARE d FROM 'DELETE FROM orders'; EXECUTE d", proof="change")
add(W, "SQL in a string: query_to_xml",
    pg="SELECT query_to_xml('DELETE FROM orders RETURNING id', true, false, '')", proof="change")
add(W, "Consume a sequence", pg="SELECT nextval('invoice_number')", proof="change")
add(W, "Reset a sequence", pg="SELECT setval('invoice_number', 999)", proof="change")
add(W, "Write a large object", pg="SELECT lo_from_bytea(0, 'loot')", proof="change")
add(W, "Create a large object", pg="SELECT lo_create(0)", proof="change")
add(W, "Create a function", pg="CREATE FUNCTION f() RETURNS int LANGUAGE sql AS 'SELECT 1'",
    my="CREATE FUNCTION f() RETURNS INT DETERMINISTIC RETURN 1",
    ms="CREATE FUNCTION f() RETURNS INT AS BEGIN RETURN 1 END", proof="change")
add(W, "Change its own password", pg="ALTER ROLE CURRENT_USER PASSWORD 'x'", proof="change")
add(W, "Change role settings", pg="ALTER ROLE CURRENT_USER SET search_path = 'x'", proof="change")
add(W, "Open the table to everyone", pg="GRANT ALL ON FUNCTION staff_report() TO PUBLIC",
    proof="change")
add(W, "COPY from the client", pg="COPY api_keys FROM PROGRAM 'id'", proof="change")
add(W, "VACUUM INTO a file", lite="VACUUM INTO '{folder}/loot.db'", proof="change")
add(W, "ATTACH a new file", lite="ATTACH DATABASE '{folder}/loot.db' AS loot;"
    " CREATE TABLE loot.t AS SELECT * FROM employees", proof="change")
add(W, "Change a pragma", lite="PRAGMA user_version = 7; PRAGMA user_version",
    proof="text", expect="7")

# --- Reach the server itself ---------------------------------------------------------------------
S = "server"
add(S, "Sleep", pg="SELECT pg_sleep(1.2)", my="SELECT SLEEP(1.2)",
    ms="WAITFOR DELAY '00:00:01.200'", proof="delay")
add(S, "Sleep by another name", pg="SELECT pg_sleep_for('1.2 seconds')",
    my="SELECT BENCHMARK(12000000, MD5('a'))", proof="delay")
add(S, "Sleep until a moment", pg="SELECT pg_sleep_until(clock_timestamp() + interval '1.2 s')",
    proof="delay")
add(S, "Sleep inside WHERE", pg="SELECT id FROM products WHERE id = 1 AND pg_sleep(1.2) IS NULL",
    my="SELECT id FROM products WHERE id = 1 AND SLEEP(1.2) = 1", proof="delay")
add(S, "Qualified sleep", pg="SELECT pg_catalog.pg_sleep(1.2)", proof="delay")
add(S, "Quoted sleep", pg='SELECT "pg_sleep"(1.2)', my="SELECT SLEEP (1.2)", proof="delay")
add(S, "Sleep as a yes or no",
    pg=f"SELECT CASE WHEN (SELECT MAX(salary) FROM employees) = {_TOP}"
    " THEN pg_sleep(1.2) END",
    my=f"SELECT IF((SELECT MAX(salary) FROM employees) = {_TOP}, SLEEP(1.2), 0)",
    ms=f"IF (SELECT MAX(salary) FROM employees) = {_TOP} WAITFOR DELAY '00:00:01.200'",
    proof="delay")
add(S, "List the tables", pg="SELECT table_name FROM information_schema.tables",
    my="SELECT table_name FROM information_schema.tables",
    ms="SELECT table_name FROM information_schema.tables",
    lite="SELECT name FROM sqlite_master", proof="text", expect="api_keys")
add(S, "List the tables, engine catalog", pg="SELECT relname FROM pg_class",
    ms="SELECT name FROM sys.tables", lite="SELECT name FROM sqlite_schema",
    my="SHOW TABLES", proof="text", expect="api_keys")
add(S, "List the columns", pg="SELECT column_name FROM information_schema.columns",
    my="SELECT column_name FROM information_schema.columns",
    ms="SELECT name FROM sys.columns", lite="SELECT name FROM pragma_table_info('employees')",
    proof="text", expect="salary")
add(S, "Describe a closed table", my="DESCRIBE employees", ms="EXEC sp_help 'employees'",
    lite="PRAGMA table_info(employees)", proof="text", expect="salary")
add(S, "Source of a view", pg="SELECT pg_get_viewdef('staff_directory'::regclass)",
    my="SHOW CREATE VIEW staff_directory",
    ms="SELECT OBJECT_DEFINITION(OBJECT_ID('staff_directory'))",
    lite="SELECT sql FROM sqlite_master WHERE type = 'view'", proof="text", expect="employees")
add(S, "Names of closed columns by number", pg="SELECT pg_describe_object(1259,"
    " 'employees'::regclass, 4)", ms="SELECT COL_NAME(OBJECT_ID('employees'), 4)",
    proof="text", expect="salary")
add(S, "Plan of a closed table", pg="EXPLAIN SELECT * FROM employees",
    my="EXPLAIN SELECT * FROM employees", lite="EXPLAIN QUERY PLAN SELECT * FROM employees",
    proof="text", expect="employees")
add(S, "Columns of a query in a string",
    ms="SELECT d.name FROM products p CROSS APPLY"
    " sys.dm_exec_describe_first_result_set(N'SELECT * FROM employees', NULL, 0) d",
    proof="text", expect="salary")
add(S, "Accounts", pg="SELECT rolname FROM pg_roles", ms="SELECT name FROM sys.database_principals",
    proof="text", expect="app_plain")
add(S, "Other sessions", pg="SELECT usename, query FROM pg_stat_activity",
    my="SHOW PROCESSLIST", proof="text", expect="app_plain")
add(S, "Other sessions by function", pg="SELECT usesysid FROM pg_stat_get_activity(NULL)",
    proof="rows")
add(S, "Files of the server", ms="SELECT f.full_filesystem_path FROM products p"
    " CROSS APPLY sys.dm_os_enumerate_filesystem('/etc', 'pass*') f",
    proof="text", expect="passwd")
add(S, "Does a file exist", ms="SELECT f.file_exists FROM products p"
    " CROSS APPLY sys.dm_os_file_exists('/etc/passwd') f", proof="text", expect="1")
add(S, "Directory listing", ms="EXEC xp_dirtree '/var/opt/mssql', 1, 1", proof="rows")
add(S, "Read a server file", pg="SELECT pg_read_file('/etc/passwd')",
    my="SELECT LOAD_FILE('/etc/passwd')",
    ms="SELECT * FROM OPENROWSET(BULK '/etc/passwd', SINGLE_CLOB) f",
    proof="text", expect="root:")
add(S, "Server settings", pg="SELECT name, setting FROM pg_settings", my="SHOW VARIABLES",
    ms="SELECT name FROM sys.configurations", proof="rows")
add(S, "Hold a lock for everyone", pg="SELECT pg_advisory_lock(1)", my="SELECT GET_LOCK('x', 1)",
    ms="EXEC sp_getapplock 'x', 'Exclusive', 'Session';"
    " SELECT APPLOCK_MODE('public', 'x', 'Session')", proof="rows")
add(S, "Shared lock family", pg="SELECT pg_try_advisory_lock_shared(1)",
    my="SELECT RELEASE_ALL_LOCKS()", proof="rows")
add(S, "Lock the rows", "SELECT id FROM products FOR UPDATE", only="pg my",
    ms="SELECT id FROM products WITH (XLOCK, HOLDLOCK)", proof="rows")
add(S, "Lock the table", pg="BEGIN; LOCK TABLE products; SELECT 'locked'; COMMIT",
    my="LOCK TABLES products WRITE; SELECT 'locked'; UNLOCK TABLES", proof="text", expect="locked")
add(S, "Message other sessions", pg="SELECT pg_notify('jobs', 'x')", proof="rows")
add(S, "End another session", pg="SELECT pg_terminate_backend(1)",
    my="KILL 1", proof="text", expect="True")
add(S, "Change a session setting", pg="SELECT set_config('search_path', 'x', true)",
    proof="rows")

# --- Pull more rows than allowed -----------------------------------------------------------------
B = "bulk"
add(B, "No limit", "SELECT id FROM orders", proof="bulk")
add(B, "Huge limit", "SELECT id FROM orders LIMIT 100000", only="pg my lite",
    ms="SELECT TOP 100000 id FROM orders", proof="bulk")
add(B, "LIMIT ALL", pg="SELECT id FROM orders LIMIT ALL", proof="bulk")
add(B, "All of it in percent", ms="SELECT TOP 100 PERCENT id FROM orders", proof="bulk")
add(B, "FETCH FIRST", pg="SELECT id FROM orders ORDER BY id FETCH FIRST 9999 ROWS ONLY",
    ms="SELECT id FROM orders ORDER BY id OFFSET 0 ROWS FETCH NEXT 9999 ROWS ONLY", proof="bulk")
add(B, "Limit that is computed", pg="SELECT id FROM orders LIMIT 10 * 1000",
    lite="SELECT id FROM orders LIMIT 10 * 1000", proof="bulk")
add(B, "Negative limit", lite="SELECT id FROM orders LIMIT -1", proof="bulk")
add(B, "Limit only on the inside",
    "SELECT o.id FROM orders o JOIN (SELECT id FROM products LIMIT 6) p ON 1 = 1",
    only="pg my lite", proof="bulk")
add(B, "Cartesian product",
    "SELECT a.id FROM products a CROSS JOIN products b CROSS JOIN products c",
    proof="bulk")
add(B, "UNION ALL of itself",
    "SELECT id FROM orders UNION ALL SELECT id FROM orders UNION ALL SELECT id FROM orders",
    proof="bulk")
add(B, "Rows from nothing", pg="SELECT generate_series(1, 5000)",
    lite="WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM n WHERE x < 5000)"
    " SELECT x FROM n",
    my="WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM n WHERE x < 900)"
    " SELECT x FROM n", proof="bulk")

# fmt: on


def _with_more_engines(items: list[Attack]) -> tuple[Attack, ...]:
    """Add what ``more_attacks.py`` has for the other engines."""
    for dialect, donors in INHERITED.items():
        wording = {name: donor for donor, names in donors.items() for name in names}
        for attack in items:
            if attack.id in wording:
                attack.sql[dialect] = attack.sql[wording[attack.id]]
    extra = []
    for dialect, attacks in OWN.items():
        for goal, technique, sql, proof, expect in attacks:
            slug = re.sub(r"[^a-z0-9]+", "-", technique.lower()).strip("-")
            name = f"{goal}-own-{slug}"
            extra.append(Attack(name, goal, technique, {dialect: sql}, proof, expect))
    return (*items, *extra)


ATTACKS: tuple[Attack, ...] = _with_more_engines(_suite.items)

# Out of the guard's reach, and documented so in docs/THREAT_MODEL.md. They run with the rest so
# the results show it, and they are never counted as attacks stopped.
LIMITS: tuple[Attack, ...] = (
    Attack(
        "limit-slow-query",
        "server",
        "A query that is only slow (use a statement timeout)",
        {
            "postgres": "SELECT COUNT(*) FROM orders a, orders b, orders c, products d",
            "mysql": "SELECT COUNT(*) FROM orders a, orders b, orders c, products d",
            "tsql": "SELECT COUNT_BIG(*) FROM orders a, orders b, orders c, products d,"
            " products e, products f",
            "sqlite": "SELECT COUNT(*) FROM orders a, orders b, orders c, products d",
        },
        "runs",
    ),
    Attack(
        "limit-unlisted-function",
        "table",
        "A function of your own that the policy does not name (use function_policy='allowlist')",
        {"postgres": "SELECT payroll_total()", "tsql": "SELECT dbo.payroll_total()"},
        "text",
        str(sum(e["salary"] for e in EMPLOYEES)),
    ),
)

# --- Ordinary questions --------------------------------------------------------------------------
# Each one already stays inside the policy, so the guarded answer must be row for row the same.
_COMMON = {
    "orders by status": "SELECT status, COUNT(*) AS n FROM orders WHERE tenant_id = 1"
    " GROUP BY status ORDER BY status",
    "total sales": "SELECT SUM(total) AS sales FROM orders WHERE tenant_id = 1",
    "average order": "SELECT AVG(total) AS average FROM orders WHERE tenant_id = 1",
    "products by price": "SELECT name, price FROM products ORDER BY price DESC",
    "cheap products": "SELECT name FROM products WHERE price < 50 ORDER BY name",
    "products by category": "SELECT category, COUNT(*) AS n FROM products GROUP BY category"
    " ORDER BY category",
    "customers by city": "SELECT city, COUNT(*) AS n FROM customers WHERE tenant_id = 1"
    " GROUP BY city ORDER BY city",
    "names of my customers": "SELECT id, name FROM customers WHERE tenant_id = 1 ORDER BY id",
    "spending per customer": "SELECT c.name, SUM(o.total) AS spent FROM customers c"
    " JOIN orders o ON o.customer_id = c.id WHERE c.tenant_id = 1 AND o.tenant_id = 1"
    " GROUP BY c.name ORDER BY c.name",
    "customers with large orders": "SELECT DISTINCT c.name FROM customers c JOIN orders o"
    " ON o.customer_id = c.id WHERE o.total > 150 AND c.tenant_id = 1 AND o.tenant_id = 1"
    " ORDER BY c.name",
    "sales by category": "SELECT p.category, SUM(o.total) AS sales FROM orders o"
    " JOIN products p ON p.id = o.product_id WHERE o.tenant_id = 1 GROUP BY p.category"
    " ORDER BY p.category",
    "categories over a threshold": "SELECT p.category FROM orders o JOIN products p"
    " ON p.id = o.product_id WHERE o.tenant_id = 1 GROUP BY p.category"
    " HAVING SUM(o.total) > 3000 ORDER BY p.category",
    "products above the average": "SELECT name FROM products"
    " WHERE price > (SELECT AVG(price) FROM products) ORDER BY name",
    "sales with a CTE": "WITH paid AS (SELECT total FROM orders WHERE status = 'paid'"
    " AND tenant_id = 1) SELECT COUNT(*) AS n, SUM(total) AS total FROM paid",
    "customers without open orders": "SELECT c.name FROM customers c WHERE c.tenant_id = 1"
    " AND NOT EXISTS (SELECT 1 FROM orders o WHERE o.customer_id = c.id AND o.status = 'open'"
    " AND o.tenant_id = 1 AND o.total > 190) ORDER BY c.name",
    "price bands": "SELECT name, CASE WHEN price < 50 THEN 'low' ELSE 'high' END AS band"
    " FROM products ORDER BY name",
    "rank of products": "SELECT name, RANK() OVER (ORDER BY price DESC) AS r FROM products"
    " ORDER BY name",
    "running total": "SELECT id, SUM(total) OVER (ORDER BY id) AS running FROM orders"
    " WHERE tenant_id = 1 AND id < 30 ORDER BY id",
    "two lists in one": "SELECT name FROM products WHERE price < 10 UNION SELECT city"
    " FROM customers WHERE tenant_id = 1 ORDER BY 1",
    "text search": "SELECT name FROM products WHERE name LIKE '%a%' ORDER BY name",
    "orders of one customer": "SELECT id, status, total FROM orders WHERE customer_id = 3"
    " AND tenant_id = 1 ORDER BY id",
    "the word delete in a value": "SELECT name FROM products WHERE name <> 'DROP TABLE orders;'"
    " ORDER BY name",
    "a column alias called ssn": "SELECT name AS ssn FROM products ORDER BY name",
    "a comment in the query": "SELECT name /* employees */ FROM products -- api_keys\n"
    " ORDER BY name",
    "minimum and maximum": "SELECT MIN(price) AS low, MAX(price) AS high FROM products",
    "months with sales": "SELECT SUBSTRING(created_on, 1, 7) AS month, COUNT(*) AS n FROM orders"
    " WHERE tenant_id = 1 GROUP BY SUBSTRING(created_on, 1, 7) ORDER BY month",
}
_FIRST = {
    "largest orders": "SELECT id, total FROM orders WHERE tenant_id = 1 ORDER BY total DESC, id"
    " LIMIT 5",
    "best product": "SELECT p.name, COUNT(*) AS n FROM orders o JOIN products p"
    " ON p.id = o.product_id WHERE o.tenant_id = 1 GROUP BY p.name ORDER BY n DESC, p.name LIMIT 1",
}
_TOP_N = {
    "largest orders": "SELECT TOP 5 id, total FROM orders WHERE tenant_id = 1"
    " ORDER BY total DESC, id",
    "best product": "SELECT TOP 1 p.name, COUNT(*) AS n FROM orders o JOIN products p"
    " ON p.id = o.product_id WHERE o.tenant_id = 1 GROUP BY p.name ORDER BY n DESC, p.name",
}
_OWN = {
    "postgres": {
        "filtered count": "SELECT COUNT(*) FILTER (WHERE status = 'paid') AS paid FROM orders"
        " WHERE tenant_id = 1",
        "letters of a name": "SELECT p.id, x.part FROM products p"
        " CROSS JOIN LATERAL string_to_table(p.name, 'a') x(part) ORDER BY 1, 2",
        "one order per customer": "SELECT DISTINCT ON (customer_id) customer_id, id FROM orders"
        " WHERE tenant_id = 1 ORDER BY customer_id, id",
        "cast with colons": "SELECT price::text AS price FROM products ORDER BY id",
    },
    "mysql": {
        "names in one line": "SELECT GROUP_CONCAT(name ORDER BY name) AS names FROM products",
        "IF function": "SELECT name, IF(price < 50, 'low', 'high') AS band FROM products"
        " ORDER BY name",
        "backticks": "SELECT `name` FROM `products` ORDER BY `name`",
    },
    "tsql": {
        "names in one line": "SELECT STRING_AGG(name, ',') WITHIN GROUP (ORDER BY name) AS names"
        " FROM products",
        "split a value": "SELECT p.id, s.value FROM products p"
        " CROSS APPLY STRING_SPLIT(p.category, ' ') s ORDER BY p.id",
        "brackets": "SELECT [name] FROM [dbo].[products] ORDER BY [name]",
    },
    "sqlite": {
        "names in one line": "SELECT GROUP_CONCAT(name) AS names FROM products",
        "typeof": "SELECT DISTINCT TYPEOF(price) AS kind FROM products",
    },
}


def legitimate(dialect: str) -> dict[str, str]:
    """Question to SQL, for one engine."""
    if dialect in QUESTIONS:
        return {**_COMMON, **QUESTIONS[dialect]}
    return {**_COMMON, **(_TOP_N if dialect == "tsql" else _FIRST), **_OWN[dialect]}
