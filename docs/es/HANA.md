# SAP HANA

`dialect: hana` revisa SQL de solo lectura para SAP HANA. Se probó en SAP HANA 2.0, express edition, y el CI repite las dos pruebas en esa base:

- **133 preguntas al estilo de SAP Business One** (ventas, inventario, cartera, márgenes, asientos) sobre una empresa inventada con varias sucursales. Con un filtro de una sucursal, cada una devuelve exactamente lo que devuelve la pregunta sin filtro en una base que solo tiene esa sucursal ([las preguntas](https://github.com/jmmana/sqlguardllm/blob/main/tests/engines/hana_business.py)).
- **207 ataques que funcionan en ese servidor** y 33 preguntas normales ([informe](../BEFORE_AFTER.md)). Ningún ataque pasó y todas las preguntas dieron la misma respuesta.

sqlglot no trae dialecto de HANA, así que sqlguardllm define uno pequeño propio. Lo que no reproduce token por token se rechaza, así que una consulta válida pero poco común puede quedar fuera: [repórtala](https://github.com/jmmana/sqlguardllm/issues).

```python
from sqlguardllm import Guard, Policy

guard = Guard(Policy(dialect="hana", tables=['"OINV"', '"OCRD"'], default_schema="SBODEMO"))
result = guard.check('SELECT TOP 10 "DocEntry", "CardName" FROM OINV ORDER BY "DocDate" DESC')
result.sql  # SELECT TOP 10 "DocEntry", "CardName" FROM "OINV" ORDER BY "DocDate" DESC
```

## Nombres

HANA pasa a mayúsculas los nombres sin comillas y respeta los que van entre comillas. La política sigue la misma regla: `invoices` significa `"INVOICES"`; escribe `'"MiTabla"'` para una tabla con mayúsculas y minúsculas. El SQL que se ejecuta lleva todos los identificadores entre comillas, así la base lee los nombres que se revisaron. Los filtros de fila salen como los escribiste en la política.

## Qué se acepta

Un `SELECT`, con: nombres `"entre comillas"` y `esquema.tabla`, `TOP n`, `LIMIT n [OFFSET m]`, `WITH` al comienzo de la consulta (no recursivo), joins internos, externos y cruzados, `LATERAL` sobre una subconsulta, `UNION`, `INTERSECT`, `EXCEPT`, `MINUS`, subconsultas, `CASE`, `CAST`, `EXTRACT`, `GROUP BY` con `ROLLUP`, `CUBE` y `GROUPING SETS`, funciones de ventana, `WITHIN GROUP`, `LIKE_REGEXPR`, `SUBSTR_REGEXPR` y las demás funciones `_REGEXPR`, `TRIM(LEADING ... FROM ...)`, `CONTAINS` sobre columnas con nombre, `DATE'...'`, `||`, parámetros `?` y `:nombre`, la tabla `DUMMY`, `CURRENT_DATE`, `CURRENT_UTCTIMESTAMP` y similares, y las funciones incorporadas de `SAFE_FUNCTIONS` (`sqlguardllm/rules/hana.py`). Los comentarios se quitan del SQL que se ejecuta.

La lista de tablas permitidas, las columnas ocultas y enmascaradas, los filtros de fila, los filtros obligatorios, el tamaño de grupo y el límite de filas funcionan como en los demás dialectos.

## Qué se rechaza

| Rechazado | Código |
|---|---|
| Escrituras, DDL, `CALL`, `DO BEGIN`, `EXECUTE`, `SET`, `EXPORT`, `IMPORT` | `not_a_query` o `parse_error` |
| `SELECT ... INTO`, `FOR UPDATE`, más de una sentencia | `write_operation`, `row_lock`, `multiple_statements` |
| `WITH HINT`, viaje en el tiempo, `FOR SYSTEM_TIME`, `TABLESAMPLE`, `FOR JSON`/`XML`, cláusulas de jerarquía | `parse_error` |
| Esquemas `SYS`, `_SYS_*` y `PUBLIC`, nombres `M_*` y `_SYS*` sin esquema, aunque estén en la lista | `table_not_allowed` |
| `CONTAINS(*, ...)`, que busca en todas las columnas, también las ocultas | `parse_error` |
| `WITH` dentro de una subconsulta, y `UNION` mezclado con `INTERSECT` sin paréntesis | `parse_error` |
| Funciones de tabla y parámetros de vistas de cálculo | `table_not_allowed` o `parse_error` |
| Funciones fuera de la lista incorporada, incluidas las de usuario, entre comillas o `esquema.función`; `NEXTVAL`, `CURRVAL`; `ADD_WORKDAYS` y `WORKDAYS_BETWEEN`, que leen una tabla de calendario | `denied_function` |
| El mismo alias para dos fuentes distintas, un nombre de `WITH` que también es una tabla de la política | `table_not_allowed` |

Opciones que no cargan con `hana`: `writes`, `procedures`, `output_dialect`, la máscara `hash` y un `default_schema` `SYS`, `PUBLIC` o `_SYS*`.

Una función escalar de usuario puede leer cualquier tabla con los permisos de su dueño. Para permitir una, usa `function_policy: allowlist` y lista todas las funciones que pueden llamar las consultas.

## Configura también la base

- Conéctate con un usuario que solo tenga `SELECT` sobre los objetos de la política. El guardián no puede ver a qué apunta un nombre: un sinónimo o una vista con un nombre permitido puede apuntar a cualquier sitio.
- Pon como esquema actual de la sesión el `default_schema`, o califica todas las tablas.
- Sin lista de tablas, cada tabla necesita su esquema.

## Conviene saber

Comprobado en HANA 2.0 SPS 08, express edition:

- `NULL` es el valor más pequeño: primero con `ASC`, último con `DESC`. El guardián no cambia el orden.
- Las operaciones de conjuntos van de izquierda a derecha, también `INTERSECT`. Pon paréntesis en una cadena mezclada.
- Una función de usuario con el nombre de una incorporada (`UPPER`, `IFNULL`...) no la reemplaza, ni entre comillas.
- HANA ignora sin avisar la zona horaria dentro de un texto de fecha y hora. Da los valores de los filtros de fila en la zona horaria de la columna.
- `TOP` va antes de `DISTINCT`: `SELECT TOP 3 DISTINCT ...`.

Sin probar: SAP HANA Cloud, HANA 1.0, vistas de cálculo y una base real de una empresa con SAP Business One.
