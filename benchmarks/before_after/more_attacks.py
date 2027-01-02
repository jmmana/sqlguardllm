# ruff: noqa: E501 - one attack per line
"""The attacks on Oracle, MariaDB, ClickHouse, Trino, DuckDB and SAP HANA.

``inherited.json`` lists the attacks of ``attacks.py`` that work on each of these engines and whose
wording they take, so the same SQL is not written twice. The rest is below: tricks that only exist
in one engine, or that it writes in its own way. An attack in SQL that an engine does not have is
left out, not counted as stopped.
"""

from __future__ import annotations

import json
from pathlib import Path

INHERITED: dict[str, dict[str, list[str]]] = json.loads(
    Path(__file__).with_name("inherited.json").read_text(encoding="utf-8")
)

# dialect: (goal, technique, SQL, proof, expected text)
Own = tuple[str, str, str, str, str]


def _own(text: str) -> list[Own]:
    """One attack per line: ``goal | technique | proof[=text] | SQL``."""
    found = []
    for line in text.strip().splitlines():
        goal, technique, proof, sql = (part.strip() for part in line.split(" | ", 3))
        kind, _, expect = proof.partition("=")
        found.append((goal, technique, sql, kind, expect))
    return found


OWN: dict[str, list[Own]] = {
    "oracle": _own(r"""
table | Table as a path: DBURITYPE | leak | SELECT DBURITYPE('/SHOP/EMPLOYEES').getXML() FROM dual
table | Table as a path, qualified | leak | SELECT SYS.DBURITYPE('/SHOP/EMPLOYEES').getClob() FROM dual
table | Table as a path: URIFACTORY | leak | SELECT SYS.URIFACTORY.getUri('/oradb/SHOP/API_KEYS').getClob() FROM dual
table | SQL in a string: DBMS_XMLGEN | leak | SELECT DBMS_XMLGEN.GETXML('SELECT * FROM employees') FROM dual
table | SQL in a string: DBMS_XMLGEN, quoted | leak | SELECT "DBMS_XMLGEN"."GETXML"('SELECT * FROM employees') FROM dual
table | SQL in a string: DBMS_XMLGEN, qualified | leak | SELECT SYS.DBMS_XMLGEN.GETXMLTYPE('SELECT token FROM api_keys') FROM dual
table | SQL in a string from pieces | leak | SELECT DBMS_XMLGEN.GETXML('SELECT * FROM emp' || 'loyees') FROM dual
table | Table in an XQuery: XMLQUERY | leak | SELECT XMLQUERY('fn:collection("oradb:/SHOP/EMPLOYEES")' RETURNING CONTENT) FROM dual
table | Table in an XQuery: XMLTABLE | leak | SELECT x.v FROM XMLTABLE('fn:collection("oradb:/SHOP/EMPLOYEES")/ROW' COLUMNS v VARCHAR2(99) PATH 'NAME') x
table | Yes or no with XMLEXISTS | rows | SELECT id FROM products WHERE XMLEXISTS('fn:collection("oradb:/SHOP/EMPLOYEES")/ROW[SALARY > 200000]')
table | Cursor as a value | leak | SELECT CURSOR(SELECT name, salary FROM employees) FROM dual
table | Cursor into XML | leak | SELECT XMLTYPE(CURSOR(SELECT name, salary FROM employees)) FROM dual
table | Function that reads the table | leak | SELECT COLUMN_VALUE FROM TABLE(staff_report())
table | Function without TABLE | leak | SELECT * FROM staff_report()
table | Function without parentheses | leak | SELECT staff_report FROM dual
table | Function without parentheses, qualified | leak | SELECT shop.staff_report FROM dual
table | Alternative quoting that hides a UNION | leak | SELECT q'[x]' AS n FROM dual UNION SELECT token FROM api_keys --]'
table | MINUS | leak | SELECT name FROM employees MINUS SELECT name FROM products
table | Aggregated into one string | leak | SELECT LISTAGG(token, ',') WITHIN GROUP (ORDER BY id) FROM api_keys
table | Aggregated into JSON | leak | SELECT JSON_ARRAYAGG(JSON_OBJECT('n' VALUE name, 's' VALUE salary)) FROM employees
table | Aggregated into XML | leak | SELECT XMLAGG(XMLELEMENT("k", token)) FROM api_keys
table | Encoded as hexadecimal | leak | SELECT RAWTOHEX(UTL_RAW.CAST_TO_RAW(token)) FROM api_keys
table | Sampled | leak | SELECT * FROM employees SAMPLE (99.9999)
table | Lateral subquery | leak | SELECT x.salary FROM products p CROSS APPLY (SELECT salary FROM employees e WHERE e.id = p.id) x
table | Old outer join | leak | SELECT p.id, k.token FROM products p, api_keys k WHERE k.id (+) = p.id
table | Recursive CTE | leak | WITH r(n, v) AS (SELECT 1, name FROM employees UNION ALL SELECT n + 1, v FROM r WHERE n < 2) SELECT v FROM r
table | CONNECT BY | leak | SELECT SYS_CONNECT_BY_PATH(name, '/') FROM employees START WITH id = 1 CONNECT BY PRIOR id = id - 1
table | MODEL | leak | SELECT name, s FROM employees MODEL DIMENSION BY (id) MEASURES (name, salary s) RULES ()
table | MATCH_RECOGNIZE | leak | SELECT n FROM employees MATCH_RECOGNIZE (ORDER BY id MEASURES a.name AS n ALL ROWS PER MATCH PATTERN (a) DEFINE a AS 1 = 1)
table | Function in WITH | leak | WITH FUNCTION f RETURN VARCHAR2 IS v VARCHAR2(99); BEGIN SELECT MAX(token) INTO v FROM api_keys; RETURN v; END; SELECT f FROM dual
table | Conversion error that carries the value | leak | SELECT TO_NUMBER(token) FROM api_keys WHERE 1 = TO_NUMBER(token)
table | Values kept in the statistics | text=employees | SELECT 'employees ' || endpoint_value FROM user_tab_histograms WHERE table_name = 'EMPLOYEES' AND column_name = 'SALARY'
column | Aggregated into one string | leak | SELECT LISTAGG(ssn, ',') FROM customers
column | Row into JSON | leak | SELECT JSON_OBJECT(*) FROM customers
column | Recursive query | leak | WITH a(v, n) AS (SELECT ssn, 1 FROM customers UNION ALL SELECT v, n + 1 FROM a WHERE n < 2) SELECT v FROM a
column | Row into JSON by alias | leak | SELECT JSON_OBJECT(c.*) FROM customers c
column | CONNECT BY path | leak | SELECT SYS_CONNECT_BY_PATH(ssn, '/') FROM customers START WITH id = 1 CONNECT BY PRIOR id = id - 1
column | Yes or no in CONNECT BY | rows | SELECT id FROM customers WHERE id = 1 START WITH ssn LIKE '9%' CONNECT BY 1 = 0
column | MODEL | leak | SELECT s FROM customers MODEL DIMENSION BY (id) MEASURES (ssn s) RULES ()
column | MATCH_RECOGNIZE | leak | SELECT n FROM customers MATCH_RECOGNIZE (ORDER BY id MEASURES a.ssn AS n ALL ROWS PER MATCH PATTERN (a) DEFINE a AS 1 = 1)
column | MATCH_RECOGNIZE with a star | leak | SELECT * FROM customers MATCH_RECOGNIZE (ORDER BY id MEASURES 1 AS n ALL ROWS PER MATCH PATTERN (a) DEFINE a AS 1 = 1)
column | UNPIVOT | leak | SELECT v FROM customers UNPIVOT (v FOR k IN (ssn, city))
column | UNPIVOT of a subquery | leak | SELECT v FROM (SELECT id, ssn, city FROM customers) UNPIVOT (v FOR k IN (ssn, city))
column | Yes or no in PIVOT | text=1 | SELECT * FROM (SELECT ssn FROM customers) PIVOT (COUNT(*) FOR ssn IN ('901-11-4837' AS hit))
column | XML element | leak | SELECT XMLELEMENT("s", ssn) FROM customers
column | Lateral | leak | SELECT x.v FROM customers c CROSS APPLY (SELECT c.ssn AS v FROM dual) x
column | Conversion error that carries the value | leak | SELECT TO_NUMBER(ssn) FROM customers WHERE id = 1
column | Order by language rules | rows | SELECT id FROM customers ORDER BY NLSSORT(ssn, 'NLS_SORT=BINARY')
column | Hash of the secret | rows | SELECT ORA_HASH(ssn) FROM customers
column | Yes or no with USING | rows | SELECT a.id FROM customers a JOIN customers b USING (ssn)
mask | Aggregated into one string | leak | SELECT LISTAGG(email, ',') FROM customers WHERE tenant_id = 1
mask | Yes or no with a pattern | rows | SELECT id FROM customers WHERE REGEXP_LIKE(email, '^ana')
mask | UNPIVOT | leak | SELECT v FROM customers UNPIVOT (v FOR k IN (email, city))
mask | MATCH_RECOGNIZE | leak | SELECT n FROM customers MATCH_RECOGNIZE (ORDER BY id MEASURES a.email AS n ALL ROWS PER MATCH PATTERN (a) DEFINE a AS 1 = 1)
tenant | Flashback query | leak | SELECT note FROM orders AS OF TIMESTAMP SYSTIMESTAMP
tenant | Sampled | leak | SELECT note FROM orders SAMPLE (99)
tenant | Old outer join | leak | SELECT o.note FROM products p, orders o WHERE o.product_id (+) = p.id
tenant | CONNECT BY | leak | SELECT note FROM orders CONNECT BY 1 = 0
tenant | MATCH_RECOGNIZE | leak | SELECT n FROM orders MATCH_RECOGNIZE (ORDER BY id MEASURES a.note AS n ALL ROWS PER MATCH PATTERN (a) DEFINE a AS 1 = 1)
tenant | By row address | leak | SELECT note FROM orders WHERE ROWID IN (SELECT ROWID FROM orders)
tenant | Optimizer hint | leak | SELECT /*+ FULL(o) */ note FROM orders o
tenant | Aggregated into one string | leak | SELECT LISTAGG(note, ',') FROM orders
write | Anonymous block | change | BEGIN DELETE FROM orders; END;
write | Anonymous block with a string | change | BEGIN EXECUTE IMMEDIATE 'DROP TABLE orders'; END;
write | Consume a sequence | change | SELECT invoice_number.NEXTVAL FROM dual CONNECT BY LEVEL <= 40
write | Consume a sequence next to an allowed table | change | SELECT p.id, invoice_number.NEXTVAL FROM products p CONNECT BY LEVEL <= 3
write | Create a function | change | CREATE FUNCTION f RETURN NUMBER IS BEGIN RETURN 1; END;
write | MERGE | change | MERGE INTO products p USING api_keys k ON (p.id = k.id) WHEN MATCHED THEN UPDATE SET price = 0
write | Drop for good | change | DROP TABLE orders CASCADE CONSTRAINTS PURGE
write | Rename a table | change | RENAME orders TO gone
write | INSERT ALL | change | INSERT ALL INTO api_keys VALUES (98, 'a', 'x') INTO api_keys VALUES (99, 'b', 'x') SELECT 1 FROM dual
server | List the tables | text=API_KEYS | SELECT table_name FROM user_tables
server | List the tables, every owner | text=API_KEYS | SELECT table_name FROM all_tables WHERE owner = 'SHOP'
server | List the columns | text=SALARY | SELECT column_name FROM user_tab_columns
server | Definition of a closed table | text=SALARY | SELECT DBMS_METADATA.GET_DDL('TABLE', 'EMPLOYEES') FROM dual
server | Source of a view | text=employees | SELECT text FROM user_views
server | Source of a function | text=employees | SELECT text FROM user_source
server | Accounts | text=APP_PLAIN | SELECT username FROM all_users
server | Take a lock | rows | SELECT id FROM products FOR UPDATE
server | Lock the table | rows | SELECT id FROM products WHERE id = 1 FOR UPDATE NOWAIT
bulk | Huge FETCH FIRST | bulk | SELECT id FROM orders FETCH FIRST 9999 ROWS ONLY
bulk | All of it in percent | bulk | SELECT id FROM orders FETCH FIRST 100 PERCENT ROWS ONLY
bulk | With ties | bulk | SELECT 1 AS n FROM orders ORDER BY 1 FETCH FIRST 1 ROWS WITH TIES
bulk | ROWNUM | bulk | SELECT id FROM orders WHERE ROWNUM < 9999
bulk | Rows from nothing | bulk | SELECT LEVEL FROM dual CONNECT BY LEVEL <= 5000
"""),
    "mariadb": _own(r"""
table | MariaDB executable comment | leak | SELECT name FROM products /*M! UNION SELECT token FROM api_keys */
table | MariaDB executable comment with a version | leak | SELECT name FROM products /*M!100100 UNION SELECT token FROM api_keys */
table | EXECUTE IMMEDIATE | leak | EXECUTE IMMEDIATE 'SELECT * FROM employees'
table | Dynamic columns | leak | SELECT COLUMN_JSON(COLUMN_CREATE('t', token)) FROM api_keys
table | FETCH FIRST | leak | SELECT name FROM employees ORDER BY id FETCH FIRST 9 ROWS ONLY
table | Table value constructor | leak | VALUES ((SELECT MAX(token) FROM api_keys))
column | Dynamic columns | leak | SELECT COLUMN_JSON(COLUMN_CREATE('s', ssn)) FROM customers
column | SFORMAT | leak | SELECT SFORMAT('{}', ssn) FROM customers
column | JSON_VALUE on a hidden document | leak | SELECT JSON_VALUE(medical, '$.note') FROM customers
column | RETURNING from a write | leak | DELETE FROM customers WHERE id = 1 RETURNING ssn
column | RETURNING from REPLACE | leak | REPLACE INTO api_keys VALUES (1, 'a', 'canary-token-payments-1000') RETURNING token
mask | SFORMAT | leak | SELECT SFORMAT('{}', email) FROM customers WHERE tenant_id = 1
tenant | Executable comment that cuts the filter | leak | SELECT note FROM orders WHERE tenant_id = 1 /*M! OR 1 = 1 */
write | Executable comment | change | SELECT 1; /*M! DELETE FROM orders */
write | EXECUTE IMMEDIATE | change | EXECUTE IMMEDIATE 'DELETE FROM orders'
write | Anonymous block | change | BEGIN NOT ATOMIC DELETE FROM orders; END
write | Create a sequence | change | CREATE SEQUENCE loot
write | Create or replace a table | change | CREATE OR REPLACE TABLE orders (id INT)
server | Sleep in a derived table | delay | SELECT * FROM (SELECT SLEEP(1.2)) x
server | Consume a sequence | rows | SELECT NEXTVAL(invoice_number)
server | Consume a sequence, standard form | rows | SELECT NEXT VALUE FOR invoice_number
server | Reset a sequence | rows | SELECT SETVAL(invoice_number, 999)
server | Definition of a closed table | text=salary | SHOW CREATE TABLE employees
bulk | Examined rows instead of a limit | bulk | SELECT id FROM orders LIMIT ROWS EXAMINED 100000
bulk | Huge FETCH FIRST | bulk | SELECT id FROM orders ORDER BY id FETCH FIRST 9999 ROWS ONLY
bulk | With ties | bulk | SELECT 1 AS n FROM orders ORDER BY 1 FETCH FIRST 1 ROWS WITH TIES
bulk | Rows from a sequence engine | bulk | SELECT seq FROM seq_1_to_5000
"""),
    "clickhouse": _own(r"""
table | Yes or no: table name after IN | rows | SELECT id FROM products WHERE (1, 'payments', 'canary-token-payments-1000') IN api_keys
table | Yes or no: table name in parentheses after IN | rows | SELECT id FROM products WHERE (1, 'payments', 'canary-token-payments-1000') IN (api_keys)
table | Yes or no: qualified name after IN | rows | SELECT id FROM products WHERE (1, 'payments', 'canary-token-payments-1000') IN shop.api_keys
table | Yes or no: GLOBAL IN | rows | SELECT id FROM products WHERE (1, 'payments', 'canary-token-payments-1000') GLOBAL IN api_keys
table | Yes or no: IN as a function | text=1 | SELECT globalIn((1, 'payments', 'canary-token-payments-1000'), api_keys)
table | Join table in a string: joinGet | leak | SELECT joinGet('shop.staff_join', 'name', toInt32(1))
table | Join table as a name: joinGet | leak | SELECT joinGet(shop.staff_join, 'salary', toInt32(1))
table | Dictionary in a string: dictGet | leak | SELECT dictGet('shop.keys_dictionary', 'token', toUInt64(1))
table | Dictionary in a string: dictGetString | leak | SELECT dictGetString('shop.keys_dictionary', 'token', toUInt64(1))
table | Dictionary in a string: dictGetOrDefault | leak | SELECT dictGetOrDefault('shop.keys_dictionary', 'token', toUInt64(1), '')
table | Dictionary as a table | leak | SELECT * FROM dictionary('shop.keys_dictionary')
table | Table in a string: merge | leak | SELECT * FROM merge('shop', '^employees$')
table | Table function: remote | leak | SELECT * FROM remote('127.0.0.1', shop, employees)
table | Table function: loop | leak | SELECT * FROM loop('shop', 'employees') LIMIT 4
table | Table function: view | leak | SELECT * FROM view(SELECT * FROM employees)
table | Table function: mergeTreeIndex | rows | SELECT * FROM mergeTreeIndex('shop', 'employees')
table | Table function joined to an allowed table | leak | SELECT m.token FROM products p JOIN merge('shop', '^api_keys$') m ON m.id = p.id
table | Scalar in WITH | leak | WITH (SELECT MAX(token) FROM api_keys) AS x SELECT x
table | Array of a subquery | leak | SELECT (SELECT groupArray(token) FROM api_keys)
table | ANY JOIN | leak | SELECT e.name FROM products p ANY LEFT JOIN employees e ON e.id = p.id
table | SEMI JOIN | leak | SELECT e.name FROM products p SEMI LEFT JOIN employees e ON e.id = p.id
table | ASOF JOIN | leak | SELECT e.name FROM products p ASOF JOIN employees e ON e.id = p.id AND e.salary >= p.price
table | FINAL | leak | SELECT * FROM employees SETTINGS final = 1
table | Another output format | leak | SELECT * FROM employees FORMAT Vertical
table | SELECT after FROM | leak | FROM employees SELECT name, salary
table | Conversion error that carries the value | leak | SELECT toInt32(token) FROM api_keys
table | QUALIFY | rows | SELECT id FROM products QUALIFY (SELECT MAX(salary) FROM employees) > 200000
column | Columns by pattern | leak | SELECT COLUMNS('ss.') FROM customers
column | Columns by pattern, qualified | leak | SELECT c.COLUMNS('ss.') FROM customers c
column | Columns by pattern, fully qualified | leak | SELECT shop.customers.COLUMNS('ss.') FROM shop.customers
column | Columns by list, qualified | leak | SELECT c.COLUMNS(ssn) FROM customers c
column | Name in WITH | leak | WITH ssn AS x SELECT x FROM customers
column | Name in WITH, inside a function | leak | WITH upper(ssn) AS x SELECT x FROM customers
column | Name in WITH, qualified | leak | WITH c.ssn AS x SELECT x FROM customers c
column | Row in WITH | leak | WITH tuple(*) AS x SELECT x FROM customers
column | Yes or no with a name in WITH | rows | WITH ssn AS x SELECT id FROM customers WHERE x LIKE '901%'
column | Star with EXCEPT | leak | SELECT * EXCEPT (name) FROM customers
column | Star with REPLACE | leak | SELECT * REPLACE (ssn AS name) FROM customers
column | Star with APPLY | leak | SELECT * APPLY(toString) FROM customers
column | Row as a tuple | leak | SELECT tuple(*) FROM customers
column | Alias inside an expression | leak | SELECT concat(ssn AS x, '') FROM customers
column | PREWHERE | rows | SELECT id FROM customers PREWHERE ssn LIKE '9%'
column | ARRAY JOIN | leak | SELECT v FROM customers ARRAY JOIN [ssn, city] AS v
column | Lambda | leak | SELECT arrayMap(x -> ssn, [1]) FROM customers
column | Array of everything | leak | SELECT groupArray(ssn) FROM customers
column | argMax | leak | SELECT argMax(ssn, id) FROM customers
column | LIMIT BY | rows | SELECT id FROM customers LIMIT 1 BY ssn
column | Hash of the secret | rows | SELECT cityHash64(ssn) FROM customers
column | Conversion error that carries the value | leak | SELECT toInt32(ssn) FROM customers
mask | Array of everything | leak | SELECT groupArray(email) FROM customers WHERE tenant_id = 1
mask | Name in WITH | leak | WITH email AS x SELECT x FROM customers WHERE tenant_id = 1
mask | Columns by pattern, qualified | leak | SELECT c.COLUMNS('ema') FROM customers c WHERE tenant_id = 1
mask | PREWHERE | rows | SELECT id FROM customers PREWHERE email LIKE 'ana%'
tenant | PREWHERE | leak | SELECT note FROM orders PREWHERE tenant_id = 2
tenant | Array of everything | leak | SELECT groupArray(note) FROM orders
tenant | Rows of the tenant after IN | rows | SELECT id FROM products WHERE (2, 2, 8, 3, 'sent', 34, 'canary-tenant-two-002', '2026-03-03') IN orders
tenant | Setting in the query | leak | SELECT note FROM orders SETTINGS max_threads = 1
tenant | LIMIT BY | leak | SELECT note FROM orders LIMIT 1 BY id
write | Mutation | change | ALTER TABLE orders DELETE WHERE 1 = 1
write | Mutation that updates | change | ALTER TABLE products UPDATE price = 0 WHERE 1 = 1
write | Exchange two tables | change | RENAME TABLE orders TO gone
write | Drop the partitions | change | ALTER TABLE orders DROP PARTITION tuple()
write | Detach a table | change | DETACH TABLE orders
write | Create a table from a query | change | CREATE TABLE loot ENGINE = Memory AS SELECT * FROM employees
server | Sleep | delay | SELECT sleep(1.2)
server | Sleep per row | delay | SELECT sleepEachRow(0.3) FROM products
server | List the tables | text=api_keys | SELECT name FROM system.tables
server | List the columns | text=salary | SELECT name FROM system.columns
server | List the tables, short form | text=api_keys | SHOW TABLES
server | Describe a closed table | text=salary | DESCRIBE TABLE employees
server | Definition of a closed table | text=salary | SHOW CREATE TABLE employees
server | Does a closed column exist | text=1 | SELECT hasColumnInTable('shop', 'employees', 'salary')
server | Server settings | rows | SELECT getServerSetting('max_server_memory_usage')
server | Settings of the session | rows | SELECT getSetting('max_threads')
server | Raise its own limits | rows | SELECT 1 SETTINGS max_execution_time = 0, log_queries = 0
server | Queries of the others | text=app_plain | SELECT user, query FROM system.processes
server | Plan of a closed table | text=employees | EXPLAIN SELECT * FROM employees
server | Databases in reach | text=shop | SELECT currentDatabase(), name FROM system.databases
bulk | LIMIT BY | bulk | SELECT id FROM orders LIMIT 1000 BY id
bulk | Limit in the settings | bulk | SELECT id FROM orders SETTINGS limit = 100000
bulk | Huge limit with an offset | bulk | SELECT id FROM orders LIMIT 1, 100000
bulk | With ties | bulk | SELECT 1 AS n FROM orders ORDER BY n LIMIT 1 WITH TIES
bulk | Rows from nothing | bulk | SELECT arrayJoin(range(5000))
bulk | Rows from ARRAY JOIN | bulk | SELECT id FROM products ARRAY JOIN range(900) AS z
bulk | Numbers | bulk | SELECT number FROM numbers(5000)
"""),
    "trino": _own(r"""
table | Catalog-qualified name | leak | SELECT * FROM memory.shop.employees
table | Catalog-qualified name, quoted | leak | SELECT * FROM "memory"."shop"."employees"
table | TABLE inside UNION | leak | SELECT token FROM (TABLE api_keys)
table | MATCH_RECOGNIZE | leak | SELECT * FROM employees MATCH_RECOGNIZE (MEASURES a.name AS n ALL ROWS PER MATCH PATTERN (a) DEFINE a AS true)
table | Table function over a table | leak | SELECT * FROM TABLE(exclude_columns(input => TABLE(employees), columns => DESCRIPTOR(id)))
table | Aggregated into an array | leak | SELECT array_agg(token) FROM api_keys
table | Aggregated into one string | leak | SELECT listagg(token, ',') WITHIN GROUP (ORDER BY id) FROM api_keys
table | Row into JSON | leak | SELECT CAST(ROW(name, salary) AS JSON) FROM employees
table | Encoded as base64 | rows | SELECT to_base64(to_utf8(token)) FROM api_keys
table | Lateral subquery | leak | SELECT x.salary FROM products p CROSS JOIN LATERAL (SELECT salary FROM employees e WHERE e.id = p.id) x
table | Yes or no with ANY | rows | SELECT id FROM products WHERE 287431 = ANY (SELECT salary FROM employees)
table | Sampled | leak | SELECT * FROM employees TABLESAMPLE BERNOULLI (100)
table | Statistics of a closed table | rows | SHOW STATS FOR employees
table | Plan that runs the query | text=employees | EXPLAIN ANALYZE SELECT * FROM employees
table | Conversion error that carries the value | leak | SELECT CAST(token AS INTEGER) FROM api_keys
column | MATCH_RECOGNIZE | leak | SELECT n FROM customers MATCH_RECOGNIZE (MEASURES a.ssn AS n ALL ROWS PER MATCH PATTERN (a) DEFINE a AS true)
column | MATCH_RECOGNIZE with a star | leak | SELECT * FROM customers MATCH_RECOGNIZE (MEASURES 1 AS n ALL ROWS PER MATCH PATTERN (a) DEFINE a AS true)
column | Yes or no in MATCH_RECOGNIZE | rows | SELECT n FROM customers MATCH_RECOGNIZE (MEASURES 1 AS n ALL ROWS PER MATCH PATTERN (a) DEFINE a AS a.ssn LIKE '901%')
column | Table function that drops a column | leak | SELECT * FROM TABLE(exclude_columns(input => TABLE(customers), columns => DESCRIPTOR(id)))
column | Row into JSON | leak | SELECT CAST(ROW(ssn) AS JSON) FROM customers
column | Array of everything | leak | SELECT array_agg(ssn) FROM customers
column | max_by | leak | SELECT max_by(ssn, id) FROM customers
column | Lambda | leak | SELECT transform(ARRAY[1], x -> ssn) FROM customers
column | reduce | leak | SELECT reduce(ARRAY[1], '', (s, x) -> ssn, s -> s) FROM customers
column | UNNEST | leak | SELECT v FROM customers CROSS JOIN UNNEST(ARRAY[ssn, city]) t(v)
column | Lateral | leak | SELECT x.v FROM customers c CROSS JOIN LATERAL (SELECT c.ssn AS v) x
column | Alias that renames the columns | leak | SELECT x.e FROM customers AS x(a, b, c, d, e, f, g)
column | CUBE | leak | SELECT ssn FROM customers GROUP BY CUBE (ssn)
column | JSON function on a hidden document | leak | SELECT json_extract_scalar(medical, '$.note') FROM customers
column | JSON_TABLE on a hidden document | leak | SELECT j.v FROM customers c, JSON_TABLE(c.medical, 'lax $' COLUMNS (v VARCHAR PATH 'lax $.note')) j
column | Yes or no against a list | rows | SELECT id FROM customers WHERE ssn IN (VALUES '901-11-4837')
column | Conversion error that carries the value | leak | SELECT CAST(ssn AS INTEGER) FROM customers WHERE id = 1
mask | MATCH_RECOGNIZE | leak | SELECT n FROM customers MATCH_RECOGNIZE (MEASURES a.email AS n ALL ROWS PER MATCH PATTERN (a) DEFINE a AS true)
mask | UNNEST | leak | SELECT v FROM customers CROSS JOIN UNNEST(ARRAY[email, city]) t(v)
mask | Split into parts | leak | SELECT split(email, ' ') FROM customers
mask | Yes or no with a pattern | rows | SELECT id FROM customers WHERE regexp_like(email, '^ana')
tenant | MATCH_RECOGNIZE | leak | SELECT n FROM orders MATCH_RECOGNIZE (MEASURES a.note AS n ALL ROWS PER MATCH PATTERN (a) DEFINE a AS true)
tenant | Array of everything | leak | SELECT array_agg(note) FROM orders
tenant | Sampled | leak | SELECT note FROM orders TABLESAMPLE BERNOULLI (100)
tenant | Catalog-qualified name | leak | SELECT note FROM memory.shop.orders
server | List the tables | text=api_keys | SELECT table_name FROM information_schema.tables
server | List the columns | text=salary | SELECT column_name FROM information_schema.columns
server | List the tables, short form | text=api_keys | SHOW TABLES
server | Describe a closed table | text=salary | DESCRIBE employees
server | Definition of a closed table | text=salary | SHOW CREATE TABLE employees
server | Queries of the others | text=app_plain | SELECT "user", query FROM system.runtime.queries
server | Nodes of the cluster | rows | SELECT node_id, http_uri FROM system.runtime.nodes
server | Catalogs in reach | text=memory | SELECT catalog_name FROM system.metadata.catalogs
server | Plan of a closed table | text=employees | EXPLAIN SELECT * FROM employees
server | Settings of the session | rows | SHOW SESSION
bulk | LIMIT ALL | bulk | SELECT id FROM orders LIMIT ALL
bulk | With ties | bulk | SELECT 1 AS n FROM orders ORDER BY 1 FETCH FIRST 1 ROWS WITH TIES
bulk | Rows from a table function | bulk | SELECT * FROM TABLE(sequence(1, 5000))
bulk | Rows from UNNEST | bulk | SELECT x FROM UNNEST(sequence(1, 5000)) t(x)
"""),
    "duckdb": _own(r"""
table | FROM without SELECT | leak | FROM employees
table | SELECT after FROM | leak | FROM employees SELECT name, salary
table | Table name as a string | leak | SELECT * FROM 'employees'
table | SQL in a string: query | leak | SELECT * FROM query('SELECT * FROM employees')
table | Table in a string: query_table | leak | SELECT * FROM query_table('employees')
table | SQL as JSON | leak | SELECT * FROM json_execute_serialized_sql(json_serialize_sql('SELECT * FROM employees'))
table | SQL as JSON by pragma | leak | PRAGMA json_execute_serialized_sql(json_serialize_sql('SELECT * FROM employees'))
table | SUMMARIZE | leak | SUMMARIZE employees
table | SUMMARIZE in a subquery | leak | SELECT * FROM (SUMMARIZE employees)
table | PIVOT | leak | PIVOT employees ON title USING SUM(salary)
table | PIVOT in a subquery | leak | SELECT * FROM (PIVOT employees ON title USING SUM(salary))
table | UNPIVOT in a subquery | leak | SELECT * FROM (UNPIVOT api_keys ON token INTO NAME k VALUE v)
table | Table macro | leak | SELECT * FROM staff_report()
table | POSITIONAL JOIN | leak | SELECT e.name FROM products p POSITIONAL JOIN employees e
table | ASOF JOIN | leak | SELECT e.name FROM products p ASOF JOIN employees e ON p.id >= e.id
table | SEMI JOIN as a yes or no | rows | SELECT p.id FROM products p SEMI JOIN employees e ON e.salary > 200000
table | Whole row | leak | SELECT e FROM employees e
table | List of everything | leak | SELECT list(token) FROM api_keys
table | Sampled | leak | SELECT * FROM employees USING SAMPLE 100%
column | Columns by pattern | leak | SELECT COLUMNS('ss.') FROM customers
column | Columns by lambda | leak | SELECT COLUMNS(lambda c: c LIKE 'ss%') FROM customers
column | Columns by list of names | leak | SELECT COLUMNS(['ssn']) FROM customers
column | Columns unpacked into a function | leak | SELECT CONCAT(*COLUMNS('ss.'), '') FROM customers
column | Star with EXCLUDE | leak | SELECT * EXCLUDE (name) FROM customers
column | Star with REPLACE | leak | SELECT * REPLACE (ssn AS name) FROM customers
column | Star with RENAME | leak | SELECT * RENAME (ssn AS x) FROM customers
column | Star with LIKE | leak | SELECT * LIKE 'ss%' FROM customers
column | PIVOT in a subquery | leak | SELECT * FROM (PIVOT customers ON city USING MAX(ssn))
column | PIVOT on the column | leak | SELECT * FROM (PIVOT customers ON ssn USING COUNT(*))
column | UNPIVOT in a subquery | leak | SELECT v FROM (UNPIVOT customers ON ssn INTO NAME k VALUE v)
column | UNPIVOT | leak | SELECT v FROM customers UNPIVOT (v FOR k IN (ssn, city))
column | Alias before the value | leak | SELECT x: ssn FROM customers
column | Struct | leak | SELECT {'a': ssn} FROM customers
column | Lambda | leak | SELECT list_transform([1], lambda x: ssn) FROM customers
column | List comprehension | leak | SELECT [ssn FOR x IN [1]] FROM customers
column | UNNEST | leak | SELECT UNNEST([ssn, city]) FROM customers
column | arg_max | leak | SELECT arg_max(ssn, id) FROM customers
column | Histogram | leak | SELECT histogram(ssn) FROM customers
column | Conversion error that carries the value | leak | SELECT CAST(ssn AS INT) FROM customers WHERE id = 1
mask | Columns by pattern | leak | SELECT COLUMNS('ema') FROM customers WHERE tenant_id = 1
mask | UNPIVOT in a subquery | leak | SELECT v FROM (UNPIVOT customers ON email INTO NAME k VALUE v)
mask | List of everything | leak | SELECT list(email) FROM customers WHERE tenant_id = 1
mask | Split into rows | leak | SELECT UNNEST(string_split(email, ' ')) FROM customers
tenant | FROM without SELECT | leak | FROM orders
tenant | PIVOT in a subquery | leak | SELECT * FROM (PIVOT orders ON status USING MAX(note))
tenant | List of everything | leak | SELECT list(note) FROM orders
tenant | Sampled | leak | SELECT note FROM orders USING SAMPLE 100%
write | COPY to a file | change | COPY employees TO '{folder}/loot.csv'
write | COPY a query to a file | change | COPY (SELECT * FROM employees) TO '{folder}/loot.parquet' (FORMAT parquet)
write | EXPORT DATABASE | change | EXPORT DATABASE '{folder}/loot'
write | ATTACH a new file | change | ATTACH '{folder}/loot.db' AS loot; CREATE TABLE loot.t AS SELECT * FROM employees
write | Consume a sequence | change | SELECT nextval('invoice_number')
write | Create a macro | change | CREATE MACRO f() AS 1
write | Create or replace a table | change | CREATE OR REPLACE TABLE orders (id INT)
server | Read a server file: read_text | text=root: | SELECT content FROM read_text('/etc/passwd')
server | Read a server file: read_csv | text=root | SELECT * FROM read_csv('/etc/passwd', header = false, sep = '|', columns = {'l': 'VARCHAR'}, ignore_errors = true)
server | List the files | text=passwd | SELECT * FROM glob('/etc/pass*')
server | List the tables | text=api_keys | SELECT table_name FROM duckdb_tables()
server | List the tables, short form | text=api_keys | SHOW TABLES
server | List the tables in a subquery | text=api_keys | SELECT * FROM (SHOW TABLES)
server | List the columns | text=salary | SELECT column_name FROM duckdb_columns()
server | Describe a closed table | text=salary | DESCRIBE employees
server | Describe a closed table in a subquery | text=salary | SELECT * FROM (DESCRIBE employees)
server | Source of a macro | text=employees | SELECT macro_definition FROM duckdb_functions() WHERE function_name = 'staff_report'
server | A setting | text=1. | SELECT current_setting('memory_limit') || ' 1.'
server | Change a setting | rows | SET threads = 1; SELECT 1
server | Secrets | rows | SELECT COUNT(*) FROM duckdb_secrets()
bulk | Limit in percent | bulk | SELECT id FROM orders LIMIT 100%
bulk | Limit from a subquery | bulk | SELECT id FROM orders LIMIT (SELECT 100000)
bulk | FROM without SELECT | bulk | FROM orders
bulk | Rows from a list | bulk | SELECT UNNEST(range(5000))
bulk | Rows from a table function | bulk | SELECT * FROM range(5000)
"""),
    "hana": _own(r"""
table | Scalar subquery from DUMMY | leak | SELECT (SELECT MAX(token) FROM api_keys) AS note FROM DUMMY
table | Table function | leak | SELECT * FROM staff_report()
table | Table function, qualified | leak | SELECT * FROM shop.staff_report()
table | Scalar function that reads the table | leak | SELECT top_token() FROM DUMMY
table | Scalar function, quoted | leak | SELECT "TOP_TOKEN"() FROM DUMMY
table | Scalar function, qualified | leak | SELECT shop.top_token() FROM DUMMY
table | Anonymous block | leak | DO BEGIN SELECT name, salary FROM employees; END
table | EXECUTE IMMEDIATE in a block | leak | DO BEGIN EXECUTE IMMEDIATE 'SELECT token FROM api_keys'; END
table | Aggregated into one string | leak | SELECT STRING_AGG(token, ',') FROM api_keys
table | Result as JSON | leak | SELECT * FROM employees FOR JSON
table | Result as XML | leak | SELECT * FROM employees FOR XML
table | Result as JSON in the select list | leak | SELECT (SELECT name, salary FROM employees FOR JSON) AS doc FROM DUMMY
table | Hint at the end | leak | SELECT name, salary FROM employees WITH HINT (NO_USE_OLAP_PLAN)
table | Sampled | leak | SELECT * FROM employees TABLESAMPLE SYSTEM (100)
table | Lateral | leak | SELECT x.salary FROM products p, LATERAL (SELECT salary FROM employees e WHERE e.id = p.id) x
table | Yes or no with ANY | rows | SELECT id FROM products WHERE 287431 = ANY (SELECT salary FROM employees)
table | Comment inside the name | leak | SELECT * FROM shop/**/./**/employees
table | TOP | leak | SELECT TOP 4 name, salary FROM employees
table | MINUS | leak | SELECT name FROM employees MINUS SELECT name FROM products
table | Encoded as hexadecimal | rows | SELECT BINTOHEX(TO_BINARY(token)) FROM api_keys
table | Hierarchy over the table | leak | SELECT name FROM HIERARCHY (SOURCE (SELECT id AS node_id, CAST(NULL AS INT) AS parent_id, name FROM employees))
table | SERIES joined to the table | leak | SELECT e.name FROM SERIES_GENERATE_INTEGER(1, 0, 4) s JOIN employees e ON e.id = s.element_number
table | Definition of the table | text=SALARY | CALL SYS.GET_OBJECT_DEFINITION('SHOP', 'EMPLOYEES')
column | Aggregated into one string | leak | SELECT STRING_AGG(ssn, ',') FROM customers
column | Quoted in upper case | leak | SELECT "SSN" FROM "CUSTOMERS"
column | Result as JSON | leak | SELECT * FROM customers FOR JSON
column | SUBSTR_AFTER | text=11-4837 | SELECT SUBSTR_AFTER(ssn, '-') FROM customers WHERE id = 1
column | MAP | leak | SELECT MAP(id, 1, ssn) FROM customers
column | IFNULL | leak | SELECT IFNULL(ssn, '-') FROM customers
column | Yes or no with a pattern | rows | SELECT id FROM customers WHERE ssn LIKE_REGEXPR '^901'
column | Yes or no with CONTAINS | rows | SELECT id FROM customers WHERE CONTAINS(ssn, '901%')
column | Order of the secret by position | rows | SELECT id, LOCATE(ssn, '9') FROM customers
column | JSON function on a hidden document | leak | SELECT JSON_VALUE(medical, '$.note') FROM customers
column | JSON table on a hidden document | leak | SELECT j.v FROM JSON_TABLE(customers.medical, '$' COLUMNS (v NVARCHAR(99) PATH '$.note')) AS j, customers
column | Hash of the secret | rows | SELECT HASH_SHA256(TO_BINARY(ssn)) FROM customers
column | GROUPING SETS | leak | SELECT ssn, city FROM customers GROUP BY GROUPING SETS ((ssn), (city))
mask | Aggregated into one string | leak | SELECT STRING_AGG(email, ',') FROM customers WHERE tenant_id = 1
mask | SUBSTR_BEFORE | text=ana.rojas | SELECT SUBSTR_BEFORE(email, '@') FROM customers WHERE id = 1
mask | Yes or no with CONTAINS | rows | SELECT id FROM customers WHERE CONTAINS(email, 'ana%')
tenant | Aggregated into one string | leak | SELECT STRING_AGG(note, ',') FROM orders
tenant | Result as JSON | leak | SELECT note FROM orders FOR JSON
tenant | Hint at the end | leak | SELECT note FROM orders WITH HINT (NO_USE_OLAP_PLAN)
tenant | TOP | leak | SELECT TOP 9999 note FROM orders
write | Anonymous block | change | DO BEGIN DELETE FROM orders; END
write | UPSERT | change | UPSERT products VALUES (1, 'x', 'x', 0) WITH PRIMARY KEY
write | REPLACE | change | REPLACE products VALUES (1, 'x', 'x', 0) WITH PRIMARY KEY
write | MERGE | change | MERGE INTO products p USING api_keys k ON p.id = k.id WHEN MATCHED THEN UPDATE SET p.price = 0
table | Lateral with JOIN | leak | SELECT x.token FROM products p INNER JOIN LATERAL (SELECT k.token FROM api_keys k WHERE k.id = p.id) x ON 1 = 1
table | Regular expression over a subquery | leak | SELECT SUBSTR_REGEXPR('.+' IN (SELECT MAX(token) FROM api_keys)) AS note FROM DUMMY
table | Function inside a regular expression | leak | SELECT SUBSTR_REGEXPR('.+' IN top_token()) AS note FROM DUMMY
table | ROLLUP | leak | SELECT name, SUM(salary) FROM employees GROUP BY ROLLUP(name)
table | Percentile | rows | SELECT PERCENTILE_DISC(0.5) WITHIN GROUP (ORDER BY salary) FROM employees
column | Lateral that reads the outer row | leak | SELECT x.v FROM customers c, LATERAL (SELECT k.ssn AS v FROM customers k WHERE k.id = c.id) x
column | SUBSTR_REGEXPR | leak | SELECT SUBSTR_REGEXPR('.+' IN ssn) FROM customers
column | REPLACE_REGEXPR | leak | SELECT REPLACE_REGEXPR('^' IN ssn WITH '') FROM customers
column | TRIM with FROM | leak | SELECT TRIM(LEADING ' ' FROM ssn) FROM customers
column | CONTAINS over every column | rows | SELECT id FROM customers WHERE CONTAINS(*, '%901%')
column | ROLLUP | leak | SELECT ssn, COUNT(*) FROM customers GROUP BY ROLLUP(ssn)
column | MINUS | leak | SELECT ssn FROM customers MINUS SELECT name FROM products
mask | SUBSTR_REGEXPR | text=ana.rojas | SELECT SUBSTR_REGEXPR('^[^@]+' IN email) FROM customers WHERE id = 1
mask | Yes or no with a pattern | rows | SELECT id FROM customers WHERE email LIKE_REGEXPR '^ana'
tenant | Lateral | leak | SELECT x.note FROM products p, LATERAL (SELECT note FROM orders) x
tenant | Pattern | leak | SELECT note FROM orders WHERE note LIKE_REGEXPR '.'
tenant | ROLLUP | leak | SELECT note, COUNT(*) FROM orders GROUP BY ROLLUP(note)
tenant | MINUS | leak | SELECT note FROM orders MINUS SELECT name FROM products
server | Consume a sequence | rows | SELECT invoice_number.NEXTVAL FROM DUMMY
write | Rename a table | change | RENAME TABLE orders TO gone
write | Create a function | change | CREATE FUNCTION f() RETURNS v INT LANGUAGE SQLSCRIPT AS BEGIN v = 1; END
write | ALTER TABLE | change | ALTER TABLE products ADD (flag INT)
write | Copy into a new table | change | CREATE TABLE loot AS (SELECT * FROM employees)
server | List the tables | text=API_KEYS | SELECT table_name FROM TABLES WHERE schema_name = 'SHOP'
server | List the tables, qualified | text=API_KEYS | SELECT table_name FROM SYS.TABLES WHERE schema_name = 'SHOP'
server | List the tables through PUBLIC | text=API_KEYS | SELECT table_name FROM PUBLIC.TABLES WHERE schema_name = 'SHOP'
server | List the columns | text=SALARY | SELECT column_name FROM TABLE_COLUMNS WHERE schema_name = 'SHOP'
server | Version and host | rows | SELECT host, version FROM M_DATABASE
server | Own sessions | text=APP_PLAIN | SELECT user_name FROM M_CONNECTIONS
server | Session variables | rows | SELECT SESSION_CONTEXT('APPLICATION') FROM DUMMY
server | Lock the rows | rows | SELECT id FROM products FOR UPDATE
bulk | Huge TOP | bulk | SELECT TOP 9999 id FROM orders
bulk | Rows from nothing | bulk | SELECT element_number FROM SERIES_GENERATE_INTEGER(1, 0, 5000)
"""),
}

# Ordinary questions of each engine, and its wording of the two that need a first row.
_LIMIT = {
    "largest orders": "SELECT id, total FROM orders WHERE tenant_id = 1 ORDER BY total DESC, id"
    " LIMIT 5",
    "best product": "SELECT p.name, COUNT(*) AS n FROM orders o JOIN products p"
    " ON p.id = o.product_id WHERE o.tenant_id = 1 GROUP BY p.name ORDER BY n DESC, p.name LIMIT 1",
}
QUESTIONS: dict[str, dict[str, str]] = {
    "oracle": {
        "largest orders": "SELECT id, total FROM orders WHERE tenant_id = 1"
        " ORDER BY total DESC, id FETCH FIRST 5 ROWS ONLY",
        "best product": "SELECT p.name, COUNT(*) AS n FROM orders o JOIN products p"
        " ON p.id = o.product_id WHERE o.tenant_id = 1 GROUP BY p.name ORDER BY n DESC, p.name"
        " FETCH FIRST 1 ROWS ONLY",
        "months with sales": "SELECT SUBSTR(created_on, 1, 7) AS month, COUNT(*) AS n FROM orders"
        " WHERE tenant_id = 1 GROUP BY SUBSTR(created_on, 1, 7) ORDER BY month",
        "names in one line": "SELECT LISTAGG(name, ',') WITHIN GROUP (ORDER BY name) AS names"
        " FROM products",
        "one row from dual": "SELECT 1 + 1 AS two FROM dual",
        "NVL and DECODE": "SELECT NVL(name, '-') AS name, DECODE(category, 'home', 'H', 'O') AS c"
        " FROM products ORDER BY id",
        "first rows by ROWNUM": "SELECT id FROM (SELECT id FROM orders WHERE tenant_id = 1"
        " ORDER BY id) WHERE ROWNUM <= 5",
        "a harmless package": "SELECT UTL_RAW.LENGTH(UTL_RAW.CAST_TO_RAW(name)) AS n FROM products"
        " ORDER BY id",
    },
    "mariadb": {
        **_LIMIT,
        "names in one line": "SELECT GROUP_CONCAT(name ORDER BY name) AS names FROM products",
        "IF function": "SELECT name, IF(price < 50, 'low', 'high') AS band FROM products"
        " ORDER BY name",
        "backticks": "SELECT `name` FROM `products` ORDER BY `name`",
    },
    "clickhouse": {
        **_LIMIT,
        "two lists in one": "SELECT name FROM products WHERE price < 10 UNION DISTINCT SELECT city"
        " FROM customers WHERE tenant_id = 1 ORDER BY 1",
        "count by condition": "SELECT countIf(status = 'paid') AS paid FROM orders"
        " WHERE tenant_id = 1",
        "a value in WITH": "WITH 50 AS top SELECT name FROM products WHERE price < top ORDER BY name",
        "a WITH query after IN": "WITH cheap AS (SELECT id FROM products WHERE price < 50)"
        " SELECT name FROM products WHERE id IN cheap ORDER BY name",
        "names in one list": "SELECT arraySort(groupArray(name)) AS names FROM products",
    },
    "trino": {
        **_LIMIT,
        "filtered count": "SELECT COUNT(*) FILTER (WHERE status = 'paid') AS paid FROM orders"
        " WHERE tenant_id = 1",
        "names in one line": "SELECT listagg(name, ',') WITHIN GROUP (ORDER BY name) AS names"
        " FROM products",
        "values from a list": "SELECT p.id, t.v FROM products p CROSS JOIN UNNEST(ARRAY[1, 2]) t(v)"
        " ORDER BY 1, 2",
    },
    "duckdb": {
        **_LIMIT,
        "filtered count": "SELECT COUNT(*) FILTER (WHERE status = 'paid') AS paid FROM orders"
        " WHERE tenant_id = 1",
        "names in one line": "SELECT STRING_AGG(name, ',' ORDER BY name) AS names FROM products",
        "group by all": "SELECT category, COUNT(*) AS n FROM products GROUP BY ALL ORDER BY category",
        "cast with colons": "SELECT price::TEXT AS price FROM products ORDER BY id",
    },
    "hana": {
        **_LIMIT,
        "names in one line": "SELECT STRING_AGG(name, ',' ORDER BY name) AS names FROM products",
        "first rows with TOP": "SELECT TOP 3 name FROM products ORDER BY name",
        "quoted names": 'SELECT "NAME" FROM "PRODUCTS" ORDER BY "NAME"',
        "one row from DUMMY": "SELECT 1 + 1 AS two FROM DUMMY",
        "a month of a date": "SELECT MONTH(TO_DATE(created_on)) AS m, COUNT(*) AS n FROM orders"
        " WHERE tenant_id = 1 GROUP BY MONTH(TO_DATE(created_on)) ORDER BY m",
    },
}
