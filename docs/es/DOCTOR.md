# Comprueba qué puede escribir la identidad de base de datos de tu agente

*English: [DOCTOR.md](../DOCTOR.md)*

> Experimental: no está cubierto por la garantía de estabilidad 1.x (ver [STABILITY.md](STABILITY.md)); puede cambiar en una versión menor.

El guard rechaza las escrituras en el SQL, pero la última defensa es la propia cuenta de la base de datos. `sqlguardllm doctor` responde una pregunta: **¿puede la identidad con la que se conecta el agente modificar las tablas a las que llega?**

```bash
pip install "sqlguardllm[db]"   # más tu driver: psycopg, pymssql o pyodbc
sqlguardllm doctor --db postgresql+psycopg://agent_ro@db.example/tienda
sqlguardllm doctor --db mssql+pymssql://agent_ro@db.example/tienda --schema dbo --format json
```

`--db` es una URL de SQLAlchemy de la identidad **del agente** (por defecto, la variable `DATABASE_URL`, igual que `sqlguardllm mcp`). `--schema` (repetible) limita el alcance, `--timeout` fija los segundos de conexión y de sentencia y `--format json` da un informe legible por máquinas.

## Veredictos y códigos de salida

| Veredicto | Salida | Significado |
|---|---|---|
| `confirmed_write_access` | 1 | Al menos una tabla o vista inspeccionada tiene `INSERT`, `UPDATE`, `DELETE` o `TRUNCATE` (PostgreSQL), o `INSERT`, `UPDATE`, `DELETE`, `ALTER`, `CONTROL` o `TAKE OWNERSHIP` (SQL Server), en toda la tabla o en algunas columnas. |
| `no_write_access_detected` | 0 | No se encontró nada **en el alcance inspeccionado**. No es una prueba de seguridad: lee la lista de lo que la comprobación no ve. |
| `inconclusive` | 3 | No se confirmó escritura, pero algo no se pudo decidir: el alcance no tiene objetos visibles o nombra un esquema no visible, una tabla foránea tiene un privilegio de escritura (decide el servidor remoto) o no se pudo leer un permiso. |
| (error) | 2 | No se pudo conectar o el motor no es compatible. |

El informe lista el alcance comprobado, cada objeto con privilegio de escritura y cuáles, el propietario de cada objeto, los privilegios elevados, por qué una comprobación fue no concluyente y un ejemplo breve de remediación.

## Qué inspecciona cada adaptador

| | PostgreSQL | SQL Server |
|---|---|---|
| Privilegios efectivos sobre objetos | `has_table_privilege` y `has_any_column_privilege`, que incluyen roles heredados y superusuario | `sys.fn_my_permissions`, que incluye roles de base de datos, permisos de esquema y `sysadmin` |
| Objetos | tablas, tablas particionadas, vistas, vistas materializadas y tablas foráneas de todos los esquemas visibles | tablas y vistas de la base de datos actual |
| Elevados | `SUPERUSER`, `CREATEROLE`, `CREATEDB`, `BYPASSRLS`, `REPLICATION`, `CREATE` en la base y en esquemas, `pg_write_all_data`, `pg_write_server_files`, `pg_execute_server_program`, `pg_read_server_files` | `sysadmin`, `securityadmin`, `serveradmin`, `bulkadmin`, `db_owner`, `db_datawriter`, `db_ddladmin`, `db_securityadmin` |
| Propiedad | el rol propietario y si la identidad es (miembro de) él | el principal propietario |
| Seguridad por filas | se anota en los objetos que la tienen | no se inspecciona |

## Lo que no ve

- Procedimientos, funciones, secuencias, sinónimos y objetos CLR. `EXECUTE` sobre un procedimiento, las funciones `SECURITY DEFINER` y los triggers pueden escribir en nombre de otro.
- Privilegios por defecto de objetos futuros, `SET ROLE`, `EXECUTE AS`, `IMPERSONATE` y el encadenamiento de propiedad.
- Otras bases de datos del clúster o servidor. SQL Server oculta los objetos sobre los que la identidad no tiene permiso, así que no aparecen.
- Lee metadatos en este momento; no prueba que una sentencia concreta tendría éxito.

## Es de solo lectura

El comando nunca intenta escribir. Cada sentencia que envía es un `SELECT` o un `SET` de sesión (una comprobación interna rechaza cualquier otra) y en PostgreSQL la transacción es `READ ONLY` con límite de tiempo. SQL Server no tiene sesión de solo lectura: allí solo se envía `SELECT`, con límite de espera de bloqueos.

La salida lleva nombres de rol, esquema y objeto, nunca la cadena de conexión ni una contraseña: los errores de conexión y del driver se reducen al tipo de excepción. Los mensajes de la herramienta están en inglés.

## Ejemplo (base de datos ficticia)

```text
$ sqlguardllm doctor --db postgresql+psycopg://ana@db.example/tienda --schema shop
sqlguardllm doctor (postgresql). Experimental: not covered by the 1.x stability guarantee ...
Identity: ana  Database: tienda
Checked scope: shop; 2 table(s) and view(s) inspected
Verdict: CONFIRMED WRITE ACCESS. This identity can change data.
Write privileges (1):
  shop.invoices (table): UPDATE
What this check cannot see:
  ...
Remediation example:
  REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON ALL TABLES IN SCHEMA public FROM agent_ro;
  ...
$ echo $?
1
```

Aquí `ana` es miembro de `agent_writers`, que tiene `UPDATE` sobre `shop.invoices`: la escritura llega por herencia, no por un permiso dado a `ana`.

## Remediación

PostgreSQL:

```sql
REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON ALL TABLES IN SCHEMA public FROM agent_ro;
REVOKE agent_writers FROM agent_ro;
ALTER ROLE agent_ro NOSUPERUSER NOCREATEROLE NOBYPASSRLS;
ALTER ROLE agent_ro SET default_transaction_read_only = on;
```

SQL Server:

```sql
ALTER ROLE db_datawriter DROP MEMBER [agent_ro];
DENY INSERT, UPDATE, DELETE, ALTER ON SCHEMA::dbo TO [agent_ro];
GRANT SELECT ON SCHEMA::dbo TO [agent_ro];
```

Vuelve a ejecutar `doctor` tras el cambio. Las pruebas con PostgreSQL 16 y SQL Server 2022 reales (identidad de solo lectura, escritura heredada, alcances no concluyentes) están en `tests/engines/test_doctor_engines.py` y las ejecuta el job `doctor` de CI.
