# Qué dice el resultado de `query`

*English: [MCP.md](../MCP.md#what-a-query-result-says)*

La herramienta `query` del [servidor MCP](../MCP.md) devuelve las filas y, además, qué hizo el guard con la consulta. Así el modelo no confunde un resultado recortado, filtrado o enmascarado con la tabla completa.

```json
{
  "status": "rewritten",
  "columns": ["id", "email"],
  "rows": [[1, "ab***"]],
  "row_count": 5,
  "truncated": true,
  "applied_limit": 5,
  "rewrites": {"row_filters": ["customers"], "masked_columns": {"customers.email": "partial"}, "limit_added": true},
  "warnings": [],
  "limit_reached": true
}
```

- **`truncated`** es exacto: es `true` solo cuando el guard cortó el resultado en el límite de filas, es decir, había más filas. Una consulta con exactamente `max_rows` filas, o con un `LIMIT` que escribió el propio modelo, da `false`. Cuando es `true`, el modelo debe acotar la consulta o agregar en lugar de suponer que vio todo. Para distinguir los dos casos el servidor ejecuta la misma consulta con una fila más permitida, y nunca devuelve esa fila extra.
- **`status`** es `allowed` (la consulta corrió tal como se escribió), `rewritten` (el guard añadió filtros por fila, máscaras o un límite) o `warned` (los [consejos](ADVICE.md) de la política la puntuaron por debajo de `warn_below`; `warnings` dice por qué).
- **`rewrites`** nombra las tablas con filtro por fila y las columnas enmascaradas, nunca el texto del filtro ni sus valores (contienen el contexto del usuario actual). `limit_added` es `true` cuando el guard añadió o bajó el `LIMIT`.
- **`applied_limit`** es el límite de filas con el que corrió la consulta, o `null` si no hay.
- **`advice`** aparece solo si la política tiene una sección [`advice`](ADVICE.md).
- **`limit_reached`** se conserva por compatibilidad y está obsoleto: es `true` siempre que `row_count` iguale el límite, aunque no se haya cortado nada. Usa `truncated`.

Un ejemplo para cada `status`:

```json
{"status": "allowed", "columns": ["name"], "rows": [["Ana"]], "row_count": 1, "truncated": false,
 "applied_limit": 5, "limit_reached": false, "warnings": [],
 "rewrites": {"row_filters": [], "masked_columns": {}, "limit_added": false}}
```

```json
{"status": "rewritten", "columns": ["name"], "rows": [["Ana"]], "row_count": 1, "truncated": false,
 "applied_limit": 100, "limit_reached": false, "warnings": [],
 "rewrites": {"row_filters": ["customers"], "masked_columns": {}, "limit_added": true}}
```

```json
{"status": "warned", "columns": ["id", "name"], "rows": [[1, "Ana"]], "row_count": 1,
 "truncated": false, "applied_limit": 100, "limit_reached": false,
 "warnings": ["query score 50/100 is below the policy's warn_below (no-filter, select-star)"],
 "rewrites": {"row_filters": [], "masked_columns": {}, "limit_added": true},
 "advice": {"score": 50, "warn": true, "findings": [], "columns": {}}}
```

Un rechazo sigue siendo un error de herramienta (`isError: true`), con el código en la primera línea del mensaje; los clientes que ignoran el contenido estructurado también lo ven.
