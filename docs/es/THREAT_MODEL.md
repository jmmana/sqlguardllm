# Modelo de amenazas

*English: [THREAT_MODEL.md](../THREAT_MODEL.md). Esta página traduce las secciones de decisión; el detalle técnico del fuzzing y de los diferenciales de parser está en inglés.*

## Qué protegemos

La confidencialidad y la integridad de una base de datos que una aplicación expone a SQL escrito por una fuente no confiable: un LLM, un agente, un plugin o un usuario final.

## El atacante

Suponemos que el atacante **controla por completo la cadena SQL**. Es el peor caso realista en las aplicaciones con LLM: por inyección de instrucciones (en la pregunta, en documentos o en filas de la propia base) o por un simple error del modelo, puede salir cualquier SQL.

El atacante **no** controla la `Policy`, el `context` que se pasa a `check()` ni las credenciales de la base de datos. Todo eso viene de la aplicación.

## Qué garantiza sqlguardllm

Si `check()` devuelve `ok`, el SQL devuelto:

1. Es una sola consulta cuyo árbol sintáctico no contiene ningún nodo de escritura, DDL, bloqueo ni cambio de sesión.
2. Lee solo tablas permitidas, nunca una columna oculta (directamente, mediante `*` o en un predicado) y no llama a ninguna función denegada.
3. Ve solo las filas que permiten los filtros por fila, vinculados a los valores de `context`.
4. Devuelve como máximo `max_rows` filas.

Y si algo no se puede entender, `check()` lo rechaza.

## Contra qué no protege

| Riesgo | Por qué queda fuera | Qué hacer |
|---|---|---|
| **Permisos de base de datos ausentes** | sqlguardllm es una capa sobre la base, no un reemplazo | Conéctate siempre con un usuario de solo lectura limitado a las tablas necesarias |
| **Consultas costosas** | El costo depende de los datos y de los planes, no de la sintaxis | Tiempos límite por sentencia, una réplica de lectura, límites de recursos por usuario |
| **Diferenciales de parser** | sqlglot puede entender una sentencia distinto que el motor real | sqlguardllm regenera el SQL a partir del árbol validado, rechaza la sintaxis no soportada y el corpus se ejecuta contra motores reales. Reporta cualquier diferencial como vulnerabilidad |
| **Datos sensibles que la política no nombra** | Las columnas ocultas, enmascaradas y [clasificadas](CLASSES.md) son columnas nombradas: una columna sensible con nombre inocente, o un valor sensible dentro de una columna JSON o de texto libre, no está protegida, y una clase no impide la inferencia con `COUNT` o `SUM` sobre la columna ([#220](https://github.com/jmmana/sqlguardllm/issues/220)) | Ejecuta `sqlguardllm classify --sample` y revisa la propuesta; mantén la política bajo revisión; oculta o enmascara columnas completas que puedan contener datos personales. Detalle en [CLASSES.md](CLASSES.md#lo-que-no-cubre) |
| **Inferencia a través de datos permitidos** | Los agregados y filtros sobre columnas permitidas pueden revelar hechos sobre las ocultas si están correlacionadas | Oculta también las columnas correlacionadas, o expón una vista sin ellas |
| **Efectos secundarios de funciones permitidas** | Cualquier función puede tener efectos secundarios, sobre todo las definidas por el usuario | Usa `function_policy="allowlist"` cuando tu base tenga funciones propias. Oracle puede llamarlas sin paréntesis, y entonces parecen una columna y la lista no las ve: nómbralas en `extra_denied_functions` y no le des permiso sobre ellas a la cuenta |
| **Canales laterales de tiempo** | Fuera del alcance de un guard a nivel de sintaxis | Tiempos límite y límites de frecuencia |
| **Una política equivocada** | sqlguardllm aplica la política que recibe | Revisa las políticas como código y pruébalas con la CLI |
| **La inyección de instrucciones en sí** | sqlguardllm no lee lenguaje natural | Hace inofensiva una inyección exitosa *para el acceso a datos*; otros efectos (respuestas erróneas) siguen ahí |
| **Inyección que viaja en los resultados** | Una fila puede decirle al modelo que lea una tabla sensible, y esa lectura es una consulta válida | En el servidor MCP, lista `untrusted_columns` y `sensitive_tables`: leer una columna no confiable contamina la sesión y las tablas sensibles se rechazan después (`tainted_session`). Solo corta la exfiltración: no impide otros engaños al modelo, no cubre datos no confiables en columnas sin listar, y la contaminación dura lo que dure el proceso del servidor ([MCP](../MCP.md#tainted-sessions-prompt-injection-in-query-results)) |
| **Escrituras (opcionales)** | Con `writes` definido, `Guard.check_write()` permite solo `INSERT`, `UPDATE` y `DELETE` de una tabla. Se rechaza una escritura escondida en una CTE, una subconsulta, `OUTPUT ... INTO` otra tabla, `RETURNING`, `UPDATE ... FROM` o una segunda sentencia, y también cualquier argumento de la sentencia que no conozca. Los filtros por fila se unen con `AND` al predicado del usuario entre paréntesis ([escrituras](../WRITES.md)) | Los triggers corren en el motor y pueden cambiar otras tablas: usa una credencial de escritura aparte con permisos mínimos. Un `WHERE 1 = 1` pasa `require_where`: confía en `max_rows` comprobado contra el conteo real y en el filtro por fila. `apply` exige una aprobación aceptada, vuelve a comprobar la política, el número de filas y las claves primarias dentro de la transacción, y registra imágenes antes y después en un libro firmado con HMAC; `undo` revalida y se niega si hubo cambios. Límites: el libro guarda datos de filas (las imágenes de un DELETE incluyen columnas ocultas), y `approval: none` aplica sin una persona (queda auditado como `waived`) |

## Supuestos

- La versión de sqlglot en uso está dentro del rango probado.
- La aplicación pasa en `context` los atributos del usuario **autenticado**, nunca valores tomados de la salida del modelo.
- La `Policy` la define quien administra la aplicación, no se construye a partir de la entrada del usuario.

## Cómo reportar

Una forma de lograr que `check()` devuelva `ok` para un SQL que rompa una de las cuatro garantías anteriores es una vulnerabilidad de seguridad. Repórtala en privado: [SECURITY.md](https://github.com/jmmana/sqlguardllm/blob/main/SECURITY.md).

## Integraciones para agentes

- **Proxy MCP.** La política cubre el argumento SQL configurado de cada herramienta mapeada. Revisa por separado las herramientas de paso directo, restringe los permisos de la credencial de base de datos y conecta el cliente solo al proxy. Consulta la [guía del proxy](PROXY.md).
- **Procedimientos almacenados.** Las llamadas permitidas usan argumentos tipados y pueden vincular valores del contexto confiable. El cuerpo se ejecuta con sus permisos de base de datos, fuera de los filtros por fila del guard. Revisa cada procedimiento antes de permitirlo. Consulta la [guía de procedimientos](../PROCEDURES.md#security).
- **Validación.** El [índice de seguridad para agentes](../AGENT_SAFETY_VALIDATION.md) enlaza las regresiones, pruebas con motores y demostraciones.

## Presupuestos de filas en MCP

El presupuesto limita la cantidad de filas entregadas por origen y sesión
dentro de un solo proceso. Si el servidor MCP carece de una identidad de
sesión para un origen con presupuesto, devuelve `row_budget_unavailable` antes
de conectarse a la base de datos. Consulta los [límites y la configuración](../DESIGN.md#mcp-row-budgets).

Las aplicaciones Python integradas pueden usar
[el historial de conjuntos para agregados](../DESIGN.md#aggregate-cohort-history-for-embedded-applications)
si obtienen las identidades de las filas y el agregado de la misma instantánea.
El historial compara los conjuntos dentro de una sesión, un origen y una ventana.
Los servidores MCP y proxy incorporados aplican sus restricciones de conjunto fijo.

En SQLite y PostgreSQL, las fuentes de agregados con historial pueden habilitar
una [comparación directa sobre su identificador entero](../DESIGN.md#mcp-row-budgets).
La lectura de integrantes y el cálculo del agregado usan la misma instantánea.
MCP aplica el umbral de diferencia a los conjuntos con y sin filtro que se
consultaron en la sesión.

## Diferenciales de parser encontrados

Lugares donde el árbol de sqlglot no decía lo que haría el motor real. Cada uno se corrigió y tiene un caso en el corpus.

| Hallazgo | Qué pasaba | Corrección |
|---|---|---|
| Columnas sin calificar en `HAVING`, `QUALIFY` y en expresiones de `ORDER BY` / `DISTINCT ON` | sqlglot las deja fuera de `Scope.columns` porque podrían ser alias del select, así que `HAVING MAX(email) > 'm'` se saltaba la regla de columnas ocultas | `scope_columns()` las vuelve a agregar y las revisa como columnas de origen |
| `TOP n PERCENT`, `FETCH FIRST n PERCENT` y `WITH TIES` | sqlglot guarda las banderas en `limit_options`; la regla del límite miraba en otro lugar, así que `max_rows` se eludía | Todo límite inexacto se reemplaza por un límite simple de `max_rows` |
| Nombres de columna con otra capitalización en MySQL (encontrado por el fuzzer) | MySQL ignora la capitalización de las columnas, aunque estén entrecomilladas, pero el dialecto MySQL de sqlglot distingue mayúsculas, así que `SELECT EMAIL FROM customers` se saltaba la regla de columnas ocultas | Las columnas ocultas y enmascaradas se comparan sin distinguir mayúsculas en todos los dialectos, lo que solo puede rechazar o enmascarar más |

Los ataques base y las consultas permitidas se ejecutan en todos los dialectos soportados, y el SQL reescrito corre en PostgreSQL 16, MySQL 8, MariaDB 11.8, SQL Server 2022, DuckDB y SQLite. Los [ataques de antes y después](../BEFORE_AFTER.md) se ejecutan en el mismo flujo en Oracle, ClickHouse, Trino, MariaDB y DuckDB.

## Fuzzing con datos canario (resumen)

El corpus contiene los ataques que alguien pensó. El fuzzing busca los que nadie pensó: una estrategia de `hypothesis` escribe consultas sobre el esquema de demostración, el guard revisa cada una y toda consulta permitida se ejecuta.

**El oráculo son los datos, no el guard.** Los valores ocultos y enmascarados contienen marcas canario; si una aparece en cualquier celda de la salida, es una fuga. Los datos viven en dos mundos que coinciden en todo lo que un rol puede ver y difieren en todo lo que no: una consulta permitida debe devolver exactamente las mismas filas en ambos. Si no, un secreto llegó a la salida sin copiarse.

**Lo que no puede demostrar.** El fuzzing es prueba, no demostración: una ejecución limpia dice que esas consultas, con esos datos, no rompieron nada. Solo prueba lo que el generador escribe, solo lo que distinguen los dos mundos, solo dos roles y ningún canal lateral. Los motores también tienen errores (DuckDB 2.0.1 ignora el `LIMIT` en un caso concreto).

El detalle completo, con las cifras de cada ejecución y todas las limitaciones, está en la [versión en inglés](../THREAT_MODEL.md#fuzzing-with-canary-data).
