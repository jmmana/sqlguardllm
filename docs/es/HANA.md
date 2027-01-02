# SAP HANA (experimental)

`dialect: hana` revisa SQL de solo lectura para SAP HANA. Es **experimental** (fuera de la garantía de estabilidad 1.x) y sigue la referencia SQL pública de SAP. Uniones, `WITH`, `GROUP BY`, `ORDER BY`, funciones de ventana, de fecha y `LIMIT` se ejecutaron en SAP HANA 2.0, express edition, con un usuario de solo lectura. El 2027-01-02 enviamos además 189 ataques que funcionan en ese servidor y 33 preguntas normales ([informe](../BEFORE_AFTER.md)): ningún ataque pasó y todas las preguntas dieron la misma respuesta. Esa ejecución es a mano; las pruebas de este repositorio son estáticas.

sqlglot no trae dialecto de HANA, así que sqlguardllm define uno pequeño propio. Lo que no reproduce token por token se rechaza. Habrá consultas válidas de HANA rechazadas; repórtalas.

```python
from sqlguardllm import Guard, Policy

guard = Guard(Policy(dialect="hana", tables=['"OINV"', '"OCRD"'], default_schema="SBODEMO"))
result = guard.check('SELECT TOP 10 "DocEntry", "CardName" FROM OINV ORDER BY "DocDate" DESC')
result.sql  # SELECT TOP 10 "DocEntry", "CardName" FROM "OINV" ORDER BY "DocDate" DESC
```

## Nombres

HANA pasa a mayúsculas los nombres sin comillas y respeta los que van entre comillas. La política sigue la misma regla: `invoices` significa `"INVOICES"`; escribe `'"MiTabla"'` para una tabla con mayúsculas y minúsculas. El SQL que se ejecuta lleva todos los identificadores entre comillas, así la base lee los nombres que se revisaron. Los filtros de fila salen como los escribiste en la política.

## Qué se acepta

Un `SELECT`, con: nombres `"entre comillas"` y `esquema.tabla`, `TOP n`, `LIMIT n [OFFSET m]`, `WITH` al comienzo de la consulta (no recursivo), joins internos, externos y cruzados, `UNION`, `INTERSECT`, `EXCEPT`, subconsultas, `CASE`, `CAST`, `EXTRACT`, funciones de ventana, `||`, parámetros `?` y `:nombre`, la tabla `DUMMY`, `CURRENT_DATE`, `CURRENT_UTCTIMESTAMP` y similares, y las funciones incorporadas de `SAFE_FUNCTIONS` (`sqlguardllm/rules/hana.py`). Los comentarios se quitan del SQL que se ejecuta.

La lista de tablas permitidas, las columnas ocultas y enmascaradas, los filtros de fila, los filtros obligatorios, el tamaño de grupo y el límite de filas funcionan como en los demás dialectos.

## Qué se rechaza

| Rechazado | Código |
|---|---|
| Escrituras, DDL, `CALL`, `DO BEGIN`, `EXECUTE`, `SET`, `EXPORT`, `IMPORT` | `not_a_query` o `parse_error` |
| `SELECT ... INTO`, `FOR UPDATE`, más de una sentencia | `write_operation`, `row_lock`, `multiple_statements` |
| `WITH HINT`, viaje en el tiempo, `FOR SYSTEM_TIME`, `TABLESAMPLE`, `FOR JSON`/`XML`, cláusulas de jerarquía | `parse_error` |
| Esquemas `SYS`, `_SYS_*` y `PUBLIC`, nombres `M_*` y `_SYS*` sin esquema, aunque estén en la lista | `table_not_allowed` |
| Funciones de tabla y parámetros de vistas de cálculo | `table_not_allowed` o `parse_error` |
| Funciones fuera de la lista incorporada, incluidas las de usuario, entre comillas o `esquema.función`; `NEXTVAL`, `CURRVAL` | `denied_function` |
| El mismo alias para dos fuentes distintas, un nombre de `WITH` que también es una tabla de la política | `table_not_allowed` |

Opciones que no cargan con `hana`: `writes`, `procedures`, `output_dialect`, la máscara `hash` y un `default_schema` `SYS`, `PUBLIC` o `_SYS*`.

Una función escalar de usuario puede leer cualquier tabla con los permisos de su dueño. Para permitir una, usa `function_policy: allowlist` y lista todas las funciones que pueden llamar las consultas.

## Configura también la base

- Conéctate con un usuario que solo tenga `SELECT` sobre los objetos de la política. El guardián no puede ver a qué apunta un nombre: un sinónimo o una vista con un nombre permitido puede apuntar a cualquier sitio.
- Pon como esquema actual de la sesión el `default_schema`, o califica todas las tablas.
- Sin lista de tablas, cada tabla necesita su esquema.

## Todavía sin verificar en un HANA real

- Que toda la sintaxis aceptada se ejecute como está escrita. `ORDER BY ... LIMIT` dentro de la subconsulta que se agrega alrededor de una operación de conjuntos, `= ANY`, `IN` de varias columnas y los literales `N'...'`/`x'...'` sí se ejecutan.
- Cómo ordena HANA los `NULL` y cómo agrupa cadenas mezcladas de `UNION`/`INTERSECT`. El orden de la consulta no se cambia.
- Que ninguna función incorporada de la lista pueda ser reemplazada por una función de usuario con el mismo nombre.
- Qué nombres sin esquema resuelven a sinónimos públicos de vistas de sistema, además de `M_*`.
- Los valores de fecha y fecha-hora de los filtros de fila (`CAST('...' AS TIMESTAMP)`), en particular con zona horaria.
