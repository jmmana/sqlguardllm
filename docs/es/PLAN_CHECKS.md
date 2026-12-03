# Comprobaciones de plan

*English: [PLAN_CHECKS.md](../PLAN_CHECKS.md)*

> Experimental: no está cubierto por la garantía de estabilidad de 1.x (véase [STABILITY.md](STABILITY.md)); puede cambiar en una versión menor.

El guard lee SQL; no sabe qué tan grandes son tus tablas ni qué índices existen. Una consulta que pasa todas las reglas aún puede leer completa una tabla de 50 millones de filas. Las **comprobaciones de plan** le preguntan a la base de datos qué haría, sin ejecutar la consulta, y juzgan la respuesta: costo estimado, filas estimadas y qué tablas se leen completas.

El [servidor MCP](../MCP.md#plan-checks-cost-guard) lo hace con `--max-cost`, `--max-plan-rows` y `--plan-full-scan`. `PlanGuard` es la misma lógica para el código que usa `Guard` directamente. No toca ninguna base de datos ni agrega dependencias: construye las sentencias `EXPLAIN`, tú las ejecutas en tu propia conexión y él lee el plan.

```python
from sqlguardllm import Guard
from sqlguardllm.plan import PlanGuard, sqlalchemy_runner

plans = PlanGuard("postgresql", max_cost=50_000, max_rows=1_000_000,
                  full_scan_tables={"events", "orders"}, on_exceed="deny")

decision = guard.check(sql, context)          # el SQL reescrito
with engine.connect() as conn:
    verdict = plans.check(decision, sqlalchemy_runner(conn))
    conn.rollback()
if not verdict.ok:
    raise RuntimeError(verdict.message())      # p. ej. "full_scan: events is read in full"
```

## Qué se explica

`check()` recibe el `CheckResult` que devolvió el guard y solo eso. Rechaza un resultado rechazado, así que el SQL que se explica es siempre el SQL **reescrito**, con los filtros por fila, las máscaras y el límite aplicados, nunca el texto del modelo. Nunca usa `ANALYZE`, que ejecutaría la consulta.

## El veredicto

`verdict.action` es `allow`, `warn` o `deny`, y `verdict.ok` es falso solo para `deny`. `verdict.reasons` lista lo que falló, cada uno con un `code` estable (`max_cost`, `max_rows`, `full_scan`, `plan_unavailable`) y un `detail` que contiene un número, el nombre de una tabla o el tipo de una excepción, nunca el SQL, un valor de contexto ni un mensaje de error de la base. `verdict.estimate` trae el costo, las filas y los escaneos que reportó el plan.

## Reglas

| Ajuste | Rechaza cuando | Motores |
|---|---|---|
| `max_cost` | El costo del planificador supera el valor (en unidades propias del motor) | PostgreSQL, MySQL, SQL Server |
| `max_rows` | El mayor número de filas estimado supera el valor | PostgreSQL, MySQL, SQL Server, DuckDB |
| `full_scan_tables` | El plan lee completa alguna de estas tablas, sin importar el costo | los cinco, SQLite incluido |

`on_exceed="warn"` deja que la consulta corra y devuelve los motivos en el veredicto. Un plan que no se puede leer sigue el mismo ajuste y nunca es una autorización. Una regla que el motor no puede responder (`max_cost` en SQLite) lanza `ValueError` al construir el `PlanGuard`.

## Ejecutar las sentencias tú mismo

`sqlalchemy_runner(conn)` sirve para SQLAlchemy. Para otro driver, `plans.statements(decision)` devuelve las sentencias que hay que ejecutar, en orden, en una misma conexión, y `check()` acepta cualquier función que las reciba y devuelva el texto del plan:

| Motor | Sentencias | Texto del plan |
|---|---|---|
| PostgreSQL | `EXPLAIN (FORMAT JSON) <sql>` | primera columna de la primera fila |
| MySQL | `EXPLAIN FORMAT=JSON <sql>` | primera columna de la primera fila |
| DuckDB | `EXPLAIN (FORMAT JSON) <sql>` | segunda columna (`explain_value`) |
| SQLite | `EXPLAIN QUERY PLAN <sql>` | la última columna de cada fila, una por línea |
| SQL Server | `SET SHOWPLAN_XML ON`, `<sql>`, `SET SHOWPLAN_XML OFF` | primera columna de la fila que devuelve la consulta |

## Permisos y límites

- Basta con `SELECT` en PostgreSQL y MySQL; SQL Server necesita `SHOWPLAN`; SQLite y DuckDB no necesitan nada extra.
- Los números son estimaciones a partir de las estadísticas de las tablas. Mantenlas al día (`ANALYZE`, `ANALYZE TABLE`, `UPDATE STATISTICS`). Las unidades cambian según el motor, así que elige los umbrales probando consultas típicas.
- **No cubre:** el derrame a disco (PostgreSQL lo informa solo en `EXPLAIN ANALYZE`, que ejecuta la consulta) ni Oracle (`EXPLAIN PLAN` escribe en una tabla, lo que no encaja con una sesión de solo lectura). El [proxy](../PROXY.md) y [`protect`](../PROTECT.md) no tienen conexión a la base, así que no ejecutan comprobaciones de plan.
- Un escaneo secuencial de DuckDB cuenta como escaneo completo aunque empuje un filtro, y un escaneo de índice que lee todo el índice también cuenta. SQLite y MySQL informan alias, que se resuelven a través del SQL.
