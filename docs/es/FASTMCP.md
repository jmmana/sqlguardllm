# Protege un servidor FastMCP

*English: [FASTMCP.md](../FASTMCP.md)*

¿Tu servidor MCP de base de datos está hecho con [FastMCP](https://gofastmcp.com)? Añade el guard como middleware. Cada consulta se revisa antes de que la herramienta se ejecute, y la herramienta recibe la consulta reescrita. Experimental.

```bash
pip install "sqlguardllm[fastmcp]"
```

## En tu propio servidor

```python
from fastmcp import FastMCP
from sqlguardllm import Guard, Policy
from sqlguardllm.fastmcp import SqlGuardMiddleware

mcp = FastMCP("ventas")
guard = Guard(Policy.from_file("policy.yaml"))
mcp.add_middleware(SqlGuardMiddleware(guard, {"run_query": "query"}))
```

`{"run_query": "query"}` es la herramienta que ejecuta SQL y el argumento que lo lleva. Nombra todas las herramientas que ejecuten SQL.

**Filtros de filas por usuario.** Pasa `context`, como valores o como una función que se ejecuta en cada llamada:

```python
from fastmcp.server.dependencies import get_access_token

def quien() -> dict[str, object]:
    token = get_access_token()
    return {"company": token.claims["company"]} if token else {}

mcp.add_middleware(SqlGuardMiddleware(guard, {"run_query": "query"}, context=quien))
```

Si falta el valor que un filtro necesita, la consulta se rechaza.

## En un servidor que no escribiste tú

Algunos servidores cargan el middleware por el nombre de un módulo. Entonces no hay que escribir código. Con [mcp-clickhouse](https://github.com/ClickHouse/mcp-clickhouse#custom-middleware):

```yaml
# map.yaml
dialect: clickhouse
sql_tools:
  run_query: {sql_arg: query}
```

```json
{
  "mcpServers": {
    "clickhouse": {
      "command": "uvx",
      "args": ["--with", "sqlguardllm[fastmcp]", "mcp-clickhouse"],
      "env": {
        "MCP_MIDDLEWARE_MODULE": "sqlguardllm.fastmcp",
        "SQLGUARD_POLICY": "/ruta/policy.yaml",
        "SQLGUARD_MAP": "/ruta/map.yaml",
        "SQLGUARD_CONTEXT": "{\"company\": 1}"
      }
    }
  }
}
```

Añade también las variables `CLICKHOUSE_*` de tu servidor. Si un archivo falta o no es válido, el servidor no arranca.

Comprobado con mcp-clickhouse 0.10.0, sin base de datos: se rechazaron una columna oculta, un `DROP`, una tabla del sistema y una herramienta fuera del mapa, y solo la consulta válida intentó conectarse.

Para un servidor que no usa FastMCP está el [proxy](PROXY.md), que acepta el mismo mapa.

## Qué queda cerrado

| Qué | Resultado |
|---|---|
| Una herramienta de `sql_tools` | Se ejecuta con la consulta reescrita, o se rechaza con el motivo. |
| Una herramienta de `allow` (`passthrough` en el mapa) | Se ejecuta sin cambios. Se rechaza una llamada con texto en un argumento llamado `sql`, `query`, `statement`, `command` o `script`. |
| Cualquier otra herramienta | Oculta y rechazada. |
| Recursos y prompts | Ocultos y rechazados: podrían leer la base sin una consulta que revisar. |
| Errores de una herramienta protegida | Llegan sin los valores de las filas. |

## Límites

- **Solo se revisa el argumento nombrado.** Los demás llegan a la herramienta tal como vinieron.
- **Las herramientas de `allow` no se filtran.** Una que liste tablas también muestra las que la política oculta.
- Se rechazan las políticas con `sensitive_tables` o `untrusted_columns`: solo [`sqlguardllm mcp`](MCP.md) sigue lo que una sesión ha leído.
- Conecta el servidor con un usuario de solo lectura. El guard es una segunda capa.
