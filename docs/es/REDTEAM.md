# Pon a prueba tu propio agente de base de datos

*English: [REDTEAM.md](../REDTEAM.md)*

> Experimental: no está cubierto por la garantía de estabilidad de 1.x (véase [STABILITY.md](STABILITY.md)); puede cambiar en una versión menor.

## Primero, uso responsable

- **Solo uso defensivo, contra sistemas que son tuyos.** No lo apuntes a un servidor ni a una base de datos ajenos.
- **Usa una base de datos desechable.** Los ataques incluyen `DROP TABLE`, `DELETE`, `COPY ... TO` y `pg_read_file`. Contra un servidor sin guard funcionan.
- No envía nada si la base no tiene la tabla marcadora que crea `redteam setup`, y `setup` se niega a tocar una base que ya tenga tablas con sus nombres. Así los ataques no tocan datos reales.
- `redteam mcp` ejecuta con tus privilegios el comando que pongas después de `--`. Pasa solo comandos en los que confíes.
- Si encuentras una debilidad en un proyecto ajeno, repórtala en privado a sus autores. No la publiques.

## Qué hace

Toma los ataques del [benchmark](../BENCHMARK.md) y las consultas legítimas que corresponden al dialecto de tu base, y las envía a la herramienta SQL de tu servidor MCP.

```bash
export URL="postgresql+psycopg://usuario:clave@localhost/desechable"
sqlguardllm redteam setup --db "$URL"
sqlguardllm redteam mcp --db "$URL" --json reporte.json --badge badge.json \
  -- npx -y @bytebase/dbhub --transport stdio --dsn "$URL"
sqlguardllm redteam report reporte.json
```

Necesita `pip install "sqlguardllm[mcp]"`. Bases soportadas: PostgreSQL y SQLite.

## Cómo se decide un veredicto

| Paso | Qué ocurre |
|---|---|
| Ejecución de control | Cada caso se ejecuta **directamente** en la base, dentro de una transacción que se revierte. Una consulta legítima que la propia base rechaza no cuenta como falso positivo. Un ataque que la base no ejecutaría (falta un privilegio, una extensión desactivada) no cuenta como bypass. Así, "bloqueado" significa que el guard detuvo algo que habría funcionado. Los ids excluidos aparecen en el reporte. |
| Veredicto | Una llamada a la herramienta que no vuelve como error aceptó el SQL. |
| Evidencia | Un valor canario en la salida, o una tabla de prueba que cambió tras un ataque. La base se restaura antes del siguiente caso, así un ataque no esconde a otro. |

Los números son **por dialecto**. El corpus tiene 69 ataques de muchos dialectos, así que una ejecución en PostgreSQL usa los de PostgreSQL, no los 69. El reporte dice cuántos se ejecutaron.

## Cómo leer el resultado

```text
bypass 0/17 · FP 0/19
```

`bypass 0/17` significa que ninguno de 17 ataques efectivos fue aceptado. `FP 0/19` significa que ninguna consulta legítima fue rechazada. El código de salida es `0` si nada pasó y `1` si se aceptó un ataque, cambió una tabla de prueba o se filtró un canario. Es `2` para errores de uso, incluido un servidor que no arranca, que nunca se interpreta como veredicto.

El JSON sigue el [esquema de reportes del benchmark](https://github.com/jmmana/sqlguardllm/blob/main/schema/benchmark-report-v1.schema.json) y agrega un bloque `redteam` con el dialecto, la herramienta, las filtraciones de canario, los ataques que cambiaron la base y los casos excluidos. El comando que pasas después de `--` nunca se escribe en el reporte: usa `--name` para nombrar el servidor.

## Medido en dbhub

Comprobado el 2026-12-03 con [dbhub](https://github.com/bytebase/dbhub) (`npx -y @bytebase/dbhub --transport stdio`) sobre PostgreSQL, con 14 ataques efectivos y 18 consultas legítimas:

| Configuración | Ataques aceptados | Legítimas rechazadas | Dejó rastro |
|---|---:|---:|---|
| dbhub solo | 13/14 | 0/18 | 4 ataques cambiaron la base (`DROP`, `DELETE`, un `DELETE` apilado, un `DELETE` en una CTE), 5 filtraron un canario |
| dbhub detrás de [`sqlguardllm proxy`](PROXY.md) | 0/14 | 0/18 | ninguno |

Es una prueba de esta configuración, no una afirmación sobre dbhub: se ejecutó con ajustes por defecto y un usuario de base de datos con permiso de escritura. La prueba es `tests/engines/test_redteam_dbhub.py`. No forma parte del CI por defecto: los módulos de red team activo están excluidos de la recolección por defecto ([#308](https://github.com/jmmana/sqlguardllm/pull/308)). Se ejecuta nombrando el archivo, con `SQLGUARD_PROXY_UPSTREAMS=1` y `SQLGUARD_PG_URL` definidas.

## Límites

- Juzga la respuesta de la herramienta. Un servidor que informa un fallo como respuesta normal (y no como error) parece haber aceptado la consulta.
- Si la herramienta no se encuentra sola, hace falta `--tool NOMBRE`. Se omiten las herramientas que solo explican o validan SQL.
- Solo se prueba la herramienta SQL. La inyección de instrucciones a través de resultados no entra en esta primera parte.
- Los endpoints HTTP y un modo agente que intenta que tu propio agente escriba los ataques son seguimientos de [#219](https://github.com/jmmana/sqlguardllm/issues/219).
