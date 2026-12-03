# Comparar políticas

*English: [POLICY_DIFF.md](../POLICY_DIFF.md)*

> Experimental: no está cubierto por la garantía de estabilidad de 1.x (véase [STABILITY.md](STABILITY.md)); puede cambiar en una versión menor.

Quien revisa un pull request que edita la política no ve **qué consultas cambian ni cómo**. Un filtro por fila eliminado o una columna sin enmascarar se pasan por alto fácilmente en un diff de YAML. `sqlguardllm diff` ejecuta un conjunto de casos con la política actual y con la propuesta, muestra qué cambió y puede hacer fallar el CI cuando algo quedó más permisivo.

```bash
git show origin/main:policy.yaml > base.yaml
sqlguardllm diff --base base.yaml --candidate policy.yaml cases.yaml \
  --format md --redact --fail-on newly-allowed,filter-removed,mask-removed
```

```text
2 of 3 cases changed, 2 policy changes
  policy: mask-removed: customers.email
  policy: filter-removed: invoices: branch_id IN ({user.branches})
CHANGED total per branch: rewritten, filter-removed
  allow -> allow (no violation)
  --- base
  +++ candidate
  @@ -1 +1 @@
  -SELECT SUM(total) FROM (SELECT * FROM invoices WHERE branch_id IN (?, ?)) AS invoices LIMIT ?
  +SELECT SUM(total) FROM invoices LIMIT ?
CHANGED customer contact: rewritten, mask-removed
  allow -> allow (no violation)
  --- base
  +++ candidate
  @@ -1 +1 @@
  -SELECT name, CASE WHEN email IS NULL THEN NULL ELSE SUBSTRING(CAST(email AS VARCHAR(?)) FROM ? FOR ?) || ? END AS email FROM customers LIMIT ?
  +SELECT name, email FROM customers LIMIT ?
GATES TRIPPED: filter-removed, mask-removed
```

## Casos

El mismo archivo que [`sqlguardllm test`](../DESIGN.md) (`cases:` con `name`, `sql`, `role`, `context`; `expect`, `violation` y `sql_contains` se aceptan y se ignoran), un archivo `.jsonl` (un objeto por línea) o un `.sql` (una consulta por línea, se omiten los comentarios `--`). Con un conjunto de políticas, cada caso necesita un `role`. Sin archivo de casos igualmente compara las dos políticas.

## Qué informa

**Por caso:** la decisión antes y después (`allow` o `deny`), los códigos de violación, un diff del SQL reescrito, las tablas con filtro por fila, las columnas enmascaradas, el límite de filas y, si los [consejos](ADVICE.md) están activos, la puntuación. Las etiquetas de cambio son `newly-allowed`, `newly-denied`, `codes-changed`, `rewritten`, `filter-removed`, `filter-added`, `mask-removed`, `mask-added`, `limit-raised`, `limit-lowered` y `score-changed`.

**Las políticas en sí**, aunque ningún caso toque el cambio: tablas agregadas o quitadas (o una lista de permitidas eliminada), columnas ocultas quitadas o agregadas (cuentan las [clases de datos](CLASSES.md)), máscaras agregadas, quitadas o cambiadas, filtros por fila agregados, quitados o cambiados, `max_rows`, funciones denegadas, filtros requeridos, tamaños mínimos de grupo de `aggregate_only`, y roles agregados o quitados en un conjunto de políticas.

## Compuertas

`--fail-on` recibe una lista separada por comas. El código de salida es `0` si ninguna se activa, `1` si alguna lo hace y `2` ante un error de uso o de política. Sin `--fail-on` solo informa.

| Compuerta | Se activa cuando |
|---|---|
| `newly-allowed` | Un caso que estaba denegado ahora se permite |
| `newly-denied` | Un caso que estaba permitido ahora se deniega |
| `filter-removed` | Se quitó un filtro por fila de la política, o del SQL reescrito de un caso |
| `mask-removed` | Se quitó una máscara, en la política o en una columna que lee un caso |
| `hidden-removed` | Una columna oculta dejó de estarlo |
| `limit-raised` | `max_rows` subió o se eliminó, o subió el límite de un caso |
| `any-change` | Cambió cualquier cosa de lo anterior o de lo siguiente |

## Salida y privacidad

`--format text` (por defecto), `json` ([esquema](https://github.com/jmmana/sqlguardllm/blob/main/schema/policy-diff-v1.schema.json)) o `md` para `$GITHUB_STEP_SUMMARY` o un comentario de PR.

Úsalo con **casos escritos por ti** que sea seguro mostrar en un pull request. La salida contiene el SQL de tus casos y el contexto que les diste (`IN (1, 2)`). `--redact` reemplaza cada literal por `?`, incluidos los números de un `LIMIT`, que quedan en su propio campo `limit`. Para tráfico privado usa el [modo sombra](SHADOW.md), que no guarda SQL.

Hay un workflow listo en [`examples/policy-diff/`](https://github.com/jmmana/sqlguardllm/tree/main/examples/policy-diff), con un par de políticas de prueba que activan las compuertas. Este repositorio las ejecuta en el CI (el workflow `Policy diff example` escribe el reporte en Markdown en el resumen del job, y un test comprueba las compuertas).

## Límites

- Prueba los casos que escribiste. Un cambio para el que nadie escribió un caso solo lo detecta la comparación de políticas, y solo en los campos que compara.
- Ambos archivos deben ser políticas o ambos conjuntos de políticas. Un rol se compara con el mismo rol.
- Nunca ejecuta una consulta: le pregunta al guard qué haría.
