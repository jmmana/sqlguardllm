# Consultas verificadas

*English: [CATALOG.md](../CATALOG.md)*

> Experimental: no está cubierto por la garantía de estabilidad de 1.x (véase [STABILITY.md](STABILITY.md)); puede cambiar en una versión menor.

Una consulta generada puede pasar todas las reglas de la política y aun así calcular mal una métrica: ventas brutas donde el negocio quiere decir ventas netas. El guard no puede notarlo. Un **catálogo** permite al equipo de datos publicar una vez, en git, la definición revisada, y que un agente la pida por nombre con valores tipados. El servidor es dueño del SQL, así que la definición se mantiene, se prueba y se audita en un solo lugar.

```
agente ──run_verified_query("net_sales_by_month", {from_date, to_date})──▶ servidor
                                 el servidor es dueño del SQL; los valores se enlazan, nunca se escriben en él
```

**La aprobación no da privilegios extra.** Una consulta del catálogo pasa por la misma política que cualquier otra: tablas y columnas permitidas, máscaras, filtros por fila enlazados al contexto confiable, el límite de filas, la transacción de solo lectura y el tiempo límite, además del [rastreo de contaminación](../MCP.md#tainted-sessions-prompt-injection-in-query-results), los [presupuestos de filas](../DESIGN.md#mcp-row-budgets) y las [comprobaciones de plan](PLAN_CHECKS.md) cuando los tengas activados.

## Puesta en marcha

```bash
# 1. Los datos de ejemplo, en una base PostgreSQL desechable
createdb sg_catalog
psql sg_catalog -f examples/catalog/fixtures.sql

# 2. Comprobar el catálogo contra la política, por rol (sirve también en CI, sin base de datos)
sqlguardllm catalog check examples/catalog/catalog.yaml \
  --policy examples/catalog/policy.yaml --role manager --context @examples/catalog/context.json

# 3. Servirlo
DATABASE_URL=postgresql+psycopg://tu_usuario@localhost/sg_catalog \
sqlguardllm mcp --policy examples/catalog/policy.yaml --role manager \
  --context @examples/catalog/context.json --catalog examples/catalog/catalog.yaml

# 4. Ejecutar las comprobaciones de los resultados de negocio esperados (también corren en CI)
SQLGUARD_PG_URL=postgresql+psycopg://tu_usuario@localhost/postgres \
uv run pytest tests/engines/test_catalog_engines.py -v
```

El servidor tiene entonces dos herramientas más junto a `query`, que no cambia: `list_verified_queries` (los ids, descripciones y parámetros tipados que este rol puede ejecutar) y `run_verified_query` (un id y sus valores).

## El archivo

YAML o JSON, guardado en git junto a la política. El ejemplo, [`examples/catalog/catalog.yaml`](https://github.com/jmmana/sqlguardllm/blob/main/examples/catalog/catalog.yaml):

```yaml
version: "2026-12-01"          # texto o entero; queda en cada evento de auditoría
dialect: postgres               # debe coincidir con el dialecto de la política
queries:
  - id: net_sales_by_month
    description: Ventas netas por mes: total de la factura menos su descuento.
    roles: [analyst, manager]   # opcional; todos los roles si se omite
    params:
      from_date: {type: date, description: Primer día incluido, required: true}
      to_date: {type: date, description: Primer día NO incluido, required: true}
    sql: >
      SELECT to_char(issued_at, 'YYYY-MM') AS month, SUM(total - discount) AS net_sales
      FROM invoices
      WHERE issued_at >= :from_date AND issued_at < :to_date
      GROUP BY 1 ORDER BY 1
```

- **`id`**: minúsculas, dígitos y `_`, empezando por letra. Estable: los agentes y las auditorías se refieren a él.
- **`sql`**: exactamente una sentencia, con marcadores `:nombre`. Nada más enlaza: `?`, `$1` y `%s` se rechazan, y un dos puntos dentro de un texto o un `::` de conversión nunca es un parámetro.
- **`params`**: cada parámetro se declara y se usa. Tipos: `string` (`max_length`, máximo 200, sin NUL), `integer` (64 bits), `number` (finito), `boolean`, `date` (`AAAA-MM-DD`). Opciones: `required` (por defecto verdadero), `default`, `enum`, `minimum`, `maximum`, `description`.
- **`roles`**: quién puede verla y ejecutarla. Un rol fuera de la lista recibe la misma respuesta que para un id que no existe.

## Qué se comprueba y cuándo

**Al arrancar** (el servidor se niega a iniciar, `catalog check` sale con error): definiciones inválidas, ids duplicados, parámetros sin declarar o sin usar, un catálogo escrito para otro dialecto que el de la política, nombres de rol desconocidos y cualquier consulta que la política rechazaría para el rol (una tabla no permitida, una columna oculta). La consulta también se comprueba tal como la reescribe el guard: la reescritura debe conservar cada parámetro, tantas veces como lo usa la plantilla.

**En cada llamada**, antes de ejecutar nada: el id y el rol, y luego cada valor contra su tipo declarado. Un parámetro ausente, desconocido o inválido es `invalid_parameters` y el mensaje nombra el parámetro, nunca el valor. Después los valores se **enlazan** por el driver; nada de lo que envía quien llama se escribe jamás en el SQL.

## El resultado

Como `query`, más el id y la versión: `status`, `rewrites` (los filtros por fila y máscaras aplicados), `truncated`, `applied_limit`, `warnings`, y `query_id` y `catalog_version`. Véase [qué dice un resultado](MCP_RESULT.md).

## El rastro de auditoría

Cada decisión se registra con `catalog_query` (el id) y `catalog_version`. El evento no contiene ningún valor de parámetro ni ninguna fila, ni siquiera con el registro de SQL en crudo activado: el SQL registrado es la plantilla, con sus marcadores `:nombre`.

## Mantener honesta una métrica

El sentido de un catálogo es que sus definiciones estén revisadas. `examples/catalog/expected.json` lista lo que cada consulta debe devolver con los datos de prueba (verificado a mano: véase el comentario en `fixtures.sql`), y `tests/engines/test_catalog_engines.py` las ejecuta. Si cambias ventas netas por ventas brutas, el SQL sigue siendo válido y la política sigue pasando, pero la prueba falla, así que el cambio no puede salir sin que nadie lo note. El mismo archivo demuestra el aislamiento entre inquilinos, las máscaras, el límite de filas y el rastro de auditoría.

## Límites

- **No es una restricción.** El agente todavía puede llamar a `query`. Un catálogo hace fácil usar la definición correcta; no prohíbe el SQL libre. Para prohibirlo, estrecha la política.
- **Un `LIMIT` no puede ser un parámetro.** El guard reemplaza un límite que no puede leer por el límite de filas de la política, así que el parámetro desaparecería; el servidor rechaza ese catálogo al arrancar y lo explica. Escribe un número, o deja que decida el límite de filas.
- **Primero PostgreSQL.** Los ejemplos y sus resultados esperados corren en PostgreSQL 16 en CI. El enlace de parámetros también se prueba en SQLite, y la conversión del SQL en las grafías de MySQL y T-SQL, pero un catálogo en otro motor no se ha ejecutado aquí contra ese motor.
- **Con autenticación OIDC** el contexto viene del token de cada persona, así que la comprobación de política que se hace al arrancar se hace en cada llamada. Los nombres de rol sí se comprueban al arrancar.
- Una consulta es una sola sentencia y de solo lectura. Las escrituras son de las [escrituras controladas](../WRITES.md), no de un catálogo.
