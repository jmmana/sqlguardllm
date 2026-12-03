# Consejos sobre consultas

*English: [ADVICE.md](../ADVICE.md)*

> Experimental: no está cubierto por la garantía de estabilidad de 1.x (véase [STABILITY.md](STABILITY.md)); puede cambiar en una versión menor.

Una consulta puede estar permitida y ser una mala idea. `SELECT * FROM orders` pasa una política permisiva, recibe `LIMIT 1000` y se ejecuta, aunque lee todas las columnas de todas las filas. Los **consejos sobre consultas** nombran esos problemas y dan a la consulta una puntuación de 1 a 100. Está **desactivado por defecto** y es **solo informativo**: nunca cambia la decisión a menos que definas `min_score`.

```yaml
# policy.yaml
dialect: postgres
tables: [orders, countries]
advice:
  small_tables: [countries]   # no-filter no aplica a estas tablas
  warn_below: 60              # marca el resultado cuando la puntuación es menor
  min_score: null             # pon un número para rechazar por debajo (véase abajo)
  weights: {select-star: 20}  # cambia una penalización por defecto
```

```bash
$ sqlguardllm check --policy policy.yaml --advice "SELECT * FROM orders"
SELECT * FROM orders LIMIT 1000
-- query score: 50/100
-- no-filter: orders (-25)
-- select-star: * (-15)
-- no-row-bound: no LIMIT, TOP or FETCH (-10)
```

En modo texto los consejos salen como comentarios SQL, así el SQL reescrito en stdout sigue siendo SQL válido. En Python es `Guard.explain(sql, context).advice`; con `--format json` y en `explain_query` del [servidor MCP](../MCP.md) es el campo `advice`. `--advice` funciona aunque la política no tenga sección `advice`.

## Qué reporta

La puntuación es `max(1, 100 − la suma de las penalizaciones)`. Un hallazgo repetido cuenta como máximo dos veces. Los hallazgos son el contrato; el número es un resumen para personas y paneles.

| Código | Se activa con | Penalización por defecto |
|---|---|---:|
| `select-star` | `*` o `t.*` en la proyección más externa | 15 |
| `no-filter` | Un `SELECT` que lee una tabla sin `WHERE`, salvo que la tabla esté en `small_tables` | 25 |
| `no-row-bound` | La consulta más externa no tiene `LIMIT`, `TOP` ni `FETCH`. Un agregado sin `GROUP BY` devuelve una fila y se exime | 10 |
| `leading-wildcard` | `LIKE '%texto'` | 10 |
| `function-on-filtered-column` | Una función o conversión sobre una columna en `WHERE` o `JOIN ... ON` (`UPPER(email) = ...`, `YEAR(created_at) = ...`) | 10 |
| `or-chain` | Más de 3 ramas `OR` sobre columnas distintas | 8 |
| `unlinked-join` | Un producto cartesiano (`CROSS JOIN`, o tablas sin condición de unión) | 25 |
| `deep-nesting` | Más de 2 niveles de subconsultas, tablas derivadas y CTE | 8 |
| `order-without-limit` | `ORDER BY` en la consulta más externa sin límite de filas | 5 |

También lista las columnas por cláusula, en dos vistas: `columns` **tal como están escritas en la consulta** (`o.total` o `total`), y `tables`, resueltas a la tabla física como lo hace `Guard.explain()` (alias, subconsultas correlacionadas y columnas sin calificar mediante el `schema` de la política): `{"orders": {"projected": ["id"], "filtered": ["total"]}}`. Las cláusulas son `projected`, `filtered`, `joined`, `grouped`, `ordered` e `in_functions`. Una columna que no se puede asignar a una sola tabla no aparece en `tables`, y una columna de una tabla derivada o CTE se cuenta en la tabla de la que viene.

## Rechazar puntuaciones bajas

Con `min_score: 80`, `check()` rechaza una consulta con puntuación menor, con el código experimental `low_query_score` y una sugerencia: nombrar las columnas, filtrar las filas y agregar un límite. Úsalo con cuidado: convierte el consejo en regla, así que prueba la política antes con [`sqlguardllm test`](../DESIGN.md).

## Lo que no hace

- Puntúa el SQL del modelo **antes** de la reescritura. Los filtros por fila, las máscaras y el límite que agrega el guard no suman, y ningún valor de contexto aparece en los consejos.
- No sabe nada de tamaños de tabla, índices ni planes. Para eso está el cost guard de [MCP.md](../MCP.md).
- Es una heurística sobre el árbol sintáctico. Una consulta puede sacar 100 y ser lenta, y `no-filter` se activa en un reporte deliberado de toda la tabla.
