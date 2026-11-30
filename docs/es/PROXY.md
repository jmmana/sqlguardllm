# Usa sqlguardllm con el servidor MCP que ya tienes

*English: [PROXY.md](../PROXY.md)*

Ya ejecutas un servidor MCP de base de datos (dbhub, Postgres MCP Pro, Supabase, uno de SQL Server) y no quieres cambiarlo. `sqlguardllm proxy` se coloca entre tu cliente MCP y ese servidor: lo arranca por ti, revisa el SQL de las herramientas que mapees y rechaza todo lo demás.

```bash
pip install "sqlguardllm[yaml]"
sqlguardllm proxy --policy policy.yaml --map proxy.yaml -- npx -y @bytebase/dbhub --dsn "postgres://reader@host/db"
```

Todo lo que va después de `--` es el comando del servidor upstream, que se ejecuta directamente (sin shell). Registra **solo el proxy** en tu cliente MCP, en lugar del servidor upstream.

## El mapa

```yaml
# proxy.yaml
dialect: postgres            # opcional; debe coincidir con el dialecto de la política
sql_tools:
  execute_sql: {sql_arg: sql}   # herramienta -> argumento que lleva el SQL
passthrough: [search_objects]   # se reenvían sin tocar
```

| Herramienta | Qué hace el proxy |
|---|---|
| En `sql_tools` | Ejecuta `Guard.check()` sobre el argumento `sql_arg`. Si se permite, reenvía el SQL **reescrito** (filtros de fila, máscaras, `LIMIT`); si no, devuelve las violaciones como error de herramienta y el upstream nunca ve la llamada. |
| En `passthrough` | Reenvía la llamada sin cambios. |
| Cualquier otra | Oculta en `tools/list` y rechazada en `tools/call` con `tool_not_allowed`. Denegar por defecto. |

El arranque falla (código de salida 2) con claves desconocidas, una herramienta en ambas listas, un `sql_arg` vacío, un mapa vacío o un `dialect` distinto del de la política. En el primer `tools/list` el proxy escribe en stderr las herramientas del upstream que oculta y las mapeadas que el upstream no ofrece.

La política, `--role`, `--context`, `--language`, `--audit-log` y `--audit-sql` funcionan igual que en `sqlguardllm mcp`. El contexto lo fijas tú al arrancar; ningún argumento de herramienta puede cambiarlo.

## Notas de seguridad

- **Las herramientas de `passthrough` no deben aceptar SQL.** El proxy no puede comprobarlo. Una herramienta que reciba SQL, el nombre de una consulta o cualquier comando libre y esté en `passthrough` se salta el guard. Si dudas, déjala fuera. Algunos servidores tienen una segunda herramienta con SQL (un `explain_query`, por ejemplo): mapéala en `sql_tools`.
- **Solo se revisa un argumento SQL**, el de `sql_arg`. Los demás argumentos se reenvían tal cual.
- **El cliente no debe llegar al upstream directamente.** No registres también el servidor upstream en el cliente.
- **Conecta el upstream con un usuario de base de datos de solo lectura.** El proxy es una segunda capa, no un reemplazo.
- La autorización sale del mapa, nunca de lo que el upstream dice ofrecer: un upstream modificado o comprometido no puede añadir herramientas. Las descripciones de herramientas son texto del upstream y llegan al modelo sin cambios.
- La línea de comandos del upstream nunca se imprime: suele contener una contraseña. Prefiere variables de entorno para los secretos.

## Verificado con servidores reales

| Servidor upstream | Versión | Resultado |
| --- | --- | --- |
| [dbhub](https://github.com/bytebase/dbhub) | 2.1.0 (`npx -y @bytebase/dbhub --transport stdio`, SQLite) | Probado el 30/11/2026 con `sqlguardllm proxy` y `examples/proxy/dbhub.yaml` (dialecto cambiado a `sqlite`): `tools/list` muestra `execute_sql` y `search_objects`; un `SUM` con filtro de filas devuelve solo las sucursales del usuario; `invoices.secret` se rechaza como `hidden_column`, otra tabla como `table_not_allowed`, `DELETE` como `not_a_query`, y una herramienta sin mapear como `tool_not_allowed`. |
| Postgres MCP Pro, un servidor MCP de SQL Server | sin probar aún | Los mapas de ejemplo no se han probado con los servidores reales. |

## Lo que el proxy aún no hace

- Solo stdio. Streamable HTTP está previsto como seguimiento.
- Solo herramientas: recursos, prompts, sampling y notificaciones de progreso del upstream no se reenvían, y `capabilities` e `instructions` del `initialize` del upstream se recortan a las herramientas.
- Sin guard de costo (`--max-cost`): el proxy no tiene conexión a la base de datos, la tiene el upstream.
- Las peticiones se atienden una a una.

## Ejemplos

Hay mapas para servidores habituales en [`examples/proxy/`](https://github.com/jmmana/sqlguardllm/tree/main/examples/proxy): `dbhub.yaml`, `postgres-mcp-pro.yaml` y una plantilla `sqlserver.yaml`. Los nombres de herramientas cambian entre versiones de estos servidores: lista las herramientas de tu versión y ajusta el mapa. Estos mapas se escribieron a partir de la documentación de cada proyecto y aún no se han ejecutado contra los servidores reales; las pruebas automáticas usan un upstream falso.
