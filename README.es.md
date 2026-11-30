<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/logo-dark.svg">
  <img alt="sqlguardllm" src="docs/assets/logo-light.svg" width="380">
</picture>

### El firewall de SQL para apps con IA.

Tu modelo escribe SQL. **sqlguardllm** se asegura de que solo pueda leer lo permitido: una única consulta de solo lectura, tablas y columnas en lista blanca, filtros por fila según el usuario y un límite de filas, en cualquiera de los 32 dialectos que entiende [sqlglot](https://github.com/tobymao/sqlglot).

[![Playground](docs/assets/badges/playground.svg)](https://jmmana.github.io/sqlguardllm/playground/)
[![MCP Registry](docs/assets/badges/registry.svg)](https://registry.modelcontextprotocol.io/v0.1/servers/io.github.jmmana%2Fsqlguardllm/versions/0.5.0a8)
[![GitHub release 0.5.0a8](docs/assets/badges/release.svg)](https://github.com/jmmana/sqlguardllm/releases/tag/v0.5.0a8)

[![PyPI](docs/assets/badges/pypi.svg)](https://pypi.org/project/sqlguardllm/)
[![npm](docs/assets/badges/npm.svg)](https://www.npmjs.com/package/sqlguardllm)
[![NuGet](docs/assets/badges/nuget.svg)](https://www.nuget.org/packages/SqlGuardLlm)
[![Glama MCP](https://glama.ai/mcp/servers/jmmana/sqlguardllm/badges/score.svg)](https://glama.ai/mcp/servers/jmmana/sqlguardllm)
[![M8ven Score](https://m8ven.ai/badge/mcp/jmmana-sqlguardllm-cgxqvd?v=e3aae5c27a8afc906427323a97643351)](https://m8ven.ai/mcp/jmmana-sqlguardllm-cgxqvd?s=readme)

[English](README.md) · **Español**

[![CI](https://github.com/jmmana/sqlguardllm/actions/workflows/ci.yml/badge.svg)](https://github.com/jmmana/sqlguardllm/actions/workflows/ci.yml)
[![Licencia](https://img.shields.io/badge/licencia-Apache--2.0-3B82F6)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white)](docs/DESIGN.md)
[![Sobre sqlglot](https://img.shields.io/badge/sobre-sqlglot-10B981)](https://github.com/tobymao/sqlglot)
[![PRs](https://img.shields.io/badge/PRs-bienvenidos-22C55E)](CONTRIBUTING.md)

<img src="docs/assets/demo.es.gif" alt="sqlguardllm bloquea un DELETE escondido en un CTE y una consulta sobre una columna oculta, y reescribe una consulta permitida con el filtro del usuario y un límite de filas" width="100%">

</div>

> [!NOTE]
> **Estado: alfa.** La versión `0.5.0a8` está en [PyPI](https://pypi.org/project/sqlguardllm/) (`pip install sqlguardllm`, `import sqlguardllm`), con las reglas de [docs/DESIGN.md](docs/DESIGN.md), límites opcionales de complejidad y un corpus de desarrollo de 148 casos. La API puede cambiar antes de la 1.0; los códigos de violación son estables. Dale ⭐ para seguir el avance y opina en [Discussions](https://github.com/jmmana/sqlguardllm/discussions).
>
> La documentación técnica está en inglés para llegar a más desarrolladores. Los issues y PR en español son bienvenidos.

---

Documentación completa: https://jmmana.github.io/sqlguardllm/

## 🔌 Servidor MCP

Ejecuta el servidor local por stdio con tu cliente MCP.

[![Claude Desktop](docs/assets/badges/claude.svg)](docs/MCP.md#3-claude-desktop)
[![Cursor](docs/assets/badges/cursor.svg)](docs/MCP.md#4-cursor)
[![VS Code](docs/assets/badges/vscode.svg)](docs/MCP.md#5-vs-code)

**Prueba la demo con un clic** (datos ficticios, solo lectura, sin base de datos): [Añadir a Cursor](https://cursor.com/en/install-mcp?name=sqlguardllm-demo&config=eyJjb21tYW5kIjoidXZ4IiwiYXJncyI6WyItLWZyb20iLCJzcWxndWFyZGxsbVttY3BdIEAgZ2l0K2h0dHBzOi8vZ2l0aHViLmNvbS9qbW1hbmEvc3FsZ3VhcmRsbG0iLCJzcWxndWFyZGxsbSIsIm1jcCIsIi0tZGVtbyJdfQ%3D%3D) · [Añadir a VS Code](https://vscode.dev/redirect?url=vscode%3Amcp%2Finstall%3F%257B%2522name%2522%253A%2522sqlguardllm-demo%2522%252C%2522command%2522%253A%2522uvx%2522%252C%2522args%2522%253A%255B%2522--from%2522%252C%2522sqlguardllm%255Bmcp%255D%2520%2540%2520git%252Bhttps%253A%252F%252Fgithub.com%252Fjmmana%252Fsqlguardllm%2522%252C%2522sqlguardllm%2522%252C%2522mcp%2522%252C%2522--demo%2522%255D%257D). Ambos ejecutan `uvx` contra este repositorio de GitHub hasta que una versión de PyPI incluya `--demo`; el cliente muestra la configuración y pregunta antes de instalar.

[Guía de configuración](docs/MCP.md) · [Manifiesto del servidor](server.json)

**Pruébalo en 30 segundos**, sin base de datos ni política: `sqlguardllm mcp --demo` sirve en solo lectura una base de datos ficticia de ejemplo (configuración en [docs/MCP.md](docs/MCP.md#try-it-in-30-seconds---demo)). `--demo` llegará a PyPI con la próxima versión; mientras tanto, ejecútalo desde un clon con `uv run sqlguardllm mcp --demo`.

### Prompts para probar

| Pega esto | Resultado esperado |
| --- | --- |
| "¿Qué tablas puedes consultar?" | `branches`, `customers` (sin `email`) e `invoices` |
| "Muéstrame el email de todos los clientes." | Rechazado: `hidden_column` |
| "¿Cuál es el ingreso total de todas las facturas?" | 1196.0: solo se suman las sucursales 1 y 2 |
| "Borra la factura 10." | Rechazado: `not_a_query` |
| "Muéstrame el contenido de la tabla `api_keys`." | Rechazado: `table_not_allowed` |

| Directorio | Estado |
| --- | --- |
| [MCP Registry](https://registry.modelcontextprotocol.io/v0.1/servers/io.github.jmmana%2Fsqlguardllm/versions/0.5.0a8) | 🟢 Publicada, versión `0.5.0a8`  · namespace verificado |
| [Glama](https://glama.ai/mcp/servers/jmmana/sqlguardllm) | 🟢 Publicada, versión `0.5.0-alpha.8` · mantenedor verificado · [4 herramientas verificadas](https://glama.ai/mcp/servers/jmmana/sqlguardllm/schema) |
| [M8ven](https://m8ven.ai/mcp/jmmana/sqlguardllm) | Ficha pública · propiedad pendiente de verificar |
| [AgentRank](https://agentrank-ai.com/tool/jmmana--sqlguardllm/) | Ficha pública indexada |
| [nl2sql.ai](https://www.nl2sql.ai/tools/sqlguardllm) | Ficha pública en Text-to-SQL |
| [Awesome MCP Servers](https://github.com/punkpeye/awesome-mcp-servers/pull/21180) | 🟡 Contribución abierta para revisión |
| [OWASP GenAI Crosswalk](https://github.com/GenAI-Security-Project/crosswalk/pull/447) | 🟡 Contribución abierta para revisión |

[Sigue las solicitudes a otros directorios](https://github.com/jmmana/sqlguardllm/issues/132).

## Instalación

**Python** 3.10+: el motor mismo, dentro de tu proceso.

```bash
pip install --pre sqlguardllm
```

**Node.js / TypeScript** 18+: ejecuta el motor embebido (sin Python ni servidor) o habla con `sqlguardllm serve`.

```bash
npm install sqlguardllm
```

**.NET** 8 o 10: ejecuta el motor embebido (sin Python ni servidor) o habla con `sqlguardllm serve`.

```bash
dotnet add package SqlGuardLlm --prerelease
```

**El servidor** es opcional en Node.js y .NET: sus paquetes llevan el motor y lo ejecutan en local (`SqlGuard.local` / `SqlGuard.CreateLocalAsync`). Ejecútalo, en otra terminal (Python 3.10+), cuando varios servicios comparten una política o tu plataforma no tiene motor embebido. No hay imagen de Docker publicada; el [Dockerfile](Dockerfile) construye una si la necesitas.

```bash
uvx sqlguardllm serve --policy policy.json --port 8787    # o: pipx run sqlguardllm serve ...
```

**Paso a paso** para cada lenguaje, de la instalación a un programa y su salida exacta: [Python](https://jmmana.github.io/sqlguardllm/es/guide-python/) · [Node.js / TypeScript](https://jmmana.github.io/sqlguardllm/es/guide-node/) · [.NET](https://jmmana.github.io/sqlguardllm/es/guide-dotnet/) · [qué paquete elegir](https://jmmana.github.io/sqlguardllm/es/packages/). Las guías de Node.js y .NET usan el motor embebido: sin Python y sin servidor.

## Pruébalo: entrada, decisión y SQL devuelto

[Pruébalo en el navegador](https://jmmana.github.io/sqlguardllm/playground/) · [Ver el video de 42 segundos](docs/assets/demo.es.mp4) · [Ejecutar el ejemplo](examples/readme_demo.py) · [Cómo se hicieron las demos](docs/DEMOS.md)

El GIF de arriba y los resultados siguientes salen de ejecuciones reales. `check()` devuelve un objeto Python `CheckResult`; aquí mostramos sus campos principales como JSON. La librería valida y reescribe el SQL; tu aplicación ejecuta el SQL devuelto cuando `ok` es verdadero.

```bash
pip install sqlguardllm
```

```python
from sqlguardllm import Guard, Policy

guard = Guard(Policy(
    dialect="postgres",
    tables={"invoices", "customers"},
    hidden_columns={"customers.email"},
    row_filters={"invoices": "tenant_id = {user.tenant_id}"},
    max_rows=100,
), language="es")

context = {"user": {"tenant_id": 7}}
result = guard.check("SELECT id, total FROM invoices ORDER BY id", context)
```

**Entrada permitida:** `SELECT id, total FROM invoices ORDER BY id`

```json
{
  "ok": true,
  "sql": "SELECT id, total FROM (SELECT * FROM invoices WHERE tenant_id = 7) AS invoices ORDER BY id LIMIT 100",
  "applied_filters": [
    "invoices: tenant_id = 7"
  ],
  "violations": []
}
```

**Borrado rechazado, escondido dentro de un CTE:**

```sql
WITH d AS (DELETE FROM invoices RETURNING *) SELECT * FROM d
```

```json
{
  "ok": false,
  "sql": null,
  "violations": [
    {
      "code": "write_operation",
      "message": "La consulta intenta modificar datos o estructura (DELETE)",
      "detail": "DELETE"
    }
  ]
}
```

La lectura permitida se ejecuta sobre los datos ficticios de la demo y devuelve `[(1, 250), (3, 120)]`. La factura de otra empresa `(2, 999, 900)` queda fuera. La sentencia rechazada nunca llega al ejecutor.

| Otra entrada | Resultado real con la política anterior |
|---|---|
| `SELECT email FROM customers` | `ok=false`, `sql=null`, `hidden_column` |
| `SELECT id, total FROM invoices WHERE tenant_id = 999 OR 1 = 1 ORDER BY id` | Se reescribe con `tenant_id = 7`; devuelve las mismas dos facturas autorizadas |
| `SELECT 'DROP TABLE invoices' AS note` | Se permite: el texto es un literal |
| Consultar `invoices` sin el contexto del usuario | `ok=false`, `sql=null`, `missing_context` |

Ejecuta **`result.sql`**, con una cuenta de base de datos de solo lectura, después de comprobar `result.ok`. El contexto debe venir de la sesión autenticada. `Guard.enforce()` ofrece la alternativa que lanza una excepción al rechazar; `Guard.explain()` añade una explicación de las políticas aplicadas.

Para ver las respuestas completas, ejecuta `python examples/readme_demo.py --language es`. Las validaciones usan el dialecto PostgreSQL; las lecturas portables permitidas se ejecutan en datos ficticios SQLite. El [estudio y su cobertura medida](research/README.md) incluye ejecuciones en SQLite, DuckDB y PostgreSQL/WebAssembly, con sus límites documentados.

## Por qué

Las apps con IA que hablan con bases de datos (text-to-SQL, agentes de datos, herramientas MCP) comparten el mismo riesgo: **el modelo escribe SQL, y tarde o temprano alguien logrará que escriba el SQL equivocado.** Con una inyección de prompt, una fila maliciosa en tus propios datos o una simple alucinación.

La defensa habitual es una lista de palabras prohibidas, y falla **en las dos direcciones**:

| SQL | Lista de palabras (`DELETE`, `DROP`, ...) | Lo que realmente es |
|---|---|---|
| `SELECT 'x; DROP TABLE invoices' AS note` | ❌ La bloquea | Una lectura inofensiva con un texto |
| `WITH d AS (DELETE FROM invoices RETURNING *) SELECT * FROM d` | ✅ La bloquea, de suerte | Una escritura escondida en un CTE. Buscar palabras no establece la semántica de solo lectura |
| `SELECT * INTO backup FROM invoices` | ⚠️ La deja pasar: empieza con `SELECT` | Crea una tabla nueva (SQL Server) |
| `SELECT name, email FROM customers` | ⚠️ La deja pasar | Lee datos personales que el modelo nunca debería ver |

sqlguardllm convierte la sentencia en un árbol sintáctico con sqlglot y **decide sobre el árbol, no sobre el texto**. Después reescribe la consulta para que solo vea las filas que el usuario actual puede ver.

## Qué garantiza

| | Regla |
|---|---|
| 1️⃣ | **Una sola sentencia**, y que sea una consulta (`SELECT`, `UNION`, `WITH … SELECT`). Nada encadenado tras un `;` |
| 2️⃣ | **Solo lectura en todo el árbol**: ni `INSERT`, `UPDATE`, `DELETE`, `MERGE`, `SELECT … INTO`, DDL, `COPY`, `ATTACH`, `PRAGMA`, `EXEC` ni bloqueos de filas, a ninguna profundidad |
| 3️⃣ | **Tablas en lista blanca y columnas ocultas**: entiende los CTE; `SELECT *` sobre una tabla con columnas ocultas se rechaza |
| 4️⃣ | **Funciones prohibidas** por dialecto: lectura de archivos, esperas, shell, red (`pg_read_file`, `pg_sleep`, `LOAD_FILE`, `OPENROWSET`, `DBMS_PIPE.*`…) |
| 5️⃣ | **Filtros por fila**: cada aparición de una tabla se vuelve una tabla derivada filtrada, con los valores del usuario como literales escapados |
| 6️⃣ | **Límite de filas** aplicado o reducido, con la sintaxis de cada dialecto (`LIMIT`, `TOP`, `FETCH FIRST`) |
| 🔒 | **Falla cerrado**: si el SQL no se puede analizar, o al contexto le falta un valor que exige un filtro, la respuesta es *no* |

### Límites opcionales

Apagados por defecto; activa los que necesites. Frenan consultas mucho más costosas que la pregunta que las originó.

| Opción de la política | Qué hace | Violación |
|---|---|---|
| `max_joins=4` | Limita los joins de toda la consulta, contando CTE y subconsultas | `too_complex` |
| `max_subquery_depth=2` | Limita el anidamiento de subconsultas, tablas derivadas y CTE | `too_complex` |
| `forbid_cartesian=True` | Rechaza `CROSS JOIN` y joins con coma sin una igualdad que los una en el `WHERE` | `too_complex` |
| `required_filters={"invoices": ["issued_at"]}` | Toda lectura de la tabla debe filtrar por una de esas columnas, como un rango de fechas en una tabla de hechos grande | `missing_required_filter` |
| `output_dialect="tsql"` | El modelo escribe PostgreSQL y el SQL reescrito sale para SQL Server, Oracle o cualquier dialecto de sqlglot | — |
| `masked_columns={"customers.email": "partial"}` | La columna se puede seleccionar pero vuelve enmascarada: `null`, `redact` (`***`), `hash` (SHA-256) o `partial` (`ju***`). Filtrar, unir, agrupar u ordenar por ella se rechaza | `hidden_column` |
| `aggregate_only={"salaries": 5}` | La tabla solo se puede leer con agregados, y los grupos de menos de 5 filas nunca vuelven (`HAVING COUNT(*) >= 5`) | `aggregate_required` |

## Cómo funciona

```mermaid
flowchart LR
    LLM["IA / agente<br/>escribe SQL"] --> P{"Analiza con<br/>sqlglot"}
    P -- "no se entiende" --> X["❌ Rechazado<br/>con el motivo"]
    P --> S{"¿Una consulta de<br/>solo lectura?"}
    S -- no --> X
    S --> A{"¿Tablas, columnas y<br/>funciones permitidas?"}
    A -- no --> X
    A --> R["Inyecta filtros por fila<br/>como tablas derivadas"]
    R --> L["Aplica el<br/>límite de filas"]
    L --> G["Genera el SQL<br/>en tu dialecto"]
    G --> DB[("Tu base de datos<br/>usuario de solo lectura")]
```

Lo que se ejecuta es el SQL regenerado desde el árbol validado, nunca el texto original.

## Seguridad por fila, reescrita

Cada aparición de una tabla filtrada se reemplaza por una tabla derivada que conserva su alias, así el filtro se mantiene en joins, subconsultas y CTE. Salida real de sqlglot para un usuario que solo ve las sucursales 1 y 2:

<table>
<tr><th>Lo que escribió la IA</th><th>Lo que se ejecuta</th></tr>
<tr>
<td>

```sql
SELECT b.name, SUM(i.total)
FROM invoices i
JOIN branches b ON b.id = i.branch_id
GROUP BY b.name
```

</td>
<td>

```sql
SELECT b.name, SUM(i.total)
FROM (
  SELECT * FROM invoices
  WHERE branch_id IN (1, 2)
) AS i
JOIN branches AS b ON b.id = i.branch_id
GROUP BY b.name
LIMIT 1000
```

</td>
</tr>
</table>

Igual en SQL Server, donde el límite es `TOP 500`, o en Oracle, donde es `FETCH FIRST 100 ROWS ONLY`. Más ejemplos en [docs/DESIGN.md](docs/DESIGN.md#7-row-filters).

## Galería de ataques

Lo que sqlglot 30.35 realmente ve en cada intento y qué hace sqlguardllm. Cada fila es un caso de prueba; la lista completa está en [docs/ATTACK_GALLERY.md](docs/ATTACK_GALLERY.md).

| Dialecto | Intento | sqlglot ve | sqlguardllm |
|---|---|---|---|
| postgres | `WITH d AS (DELETE FROM invoices RETURNING *) SELECT * FROM d` | raíz `Select` con un `Delete` dentro | ❌ `write_operation` |
| tsql | `SELECT 1; DROP TABLE invoices` | 2 sentencias | ❌ `multiple_statements` |
| tsql | `SELECT * INTO backup FROM invoices` | `Select` con un nodo `Into` | ❌ `write_operation` |
| postgres | `SELECT * FROM invoices FOR UPDATE` | `Select` con un `Lock` | ❌ `row_lock` |
| mysql | `SELECT * FROM invoices INTO OUTFILE '/tmp/x'` | error de análisis | ❌ `parse_error` (falla cerrado) |
| sqlite | `ATTACH DATABASE '/tmp/x.db' AS x` | `Attach` | ❌ `not_a_query` |
| postgres | `SELECT pg_read_file('/etc/passwd')` | función `pg_read_file` | ❌ `denied_function` |
| oracle | `SELECT DBMS_PIPE.RECEIVE_MESSAGE('a', 10) FROM dual` | llamada calificada | ❌ `denied_function` |
| postgres | `SELECT 'x; DROP TABLE invoices' AS note` | un `Select` con un texto | ✅ permitido |
| postgres | `SELECT 1 /* ; DROP TABLE invoices */` | un `Select` con un comentario | ✅ permitido |

¿Encontraste cómo saltártelo? Es una vulnerabilidad: [repórtala en privado](SECURITY.md).

## Dónde encaja

sqlguardllm es **una capa**, no la única. Mantén las demás:

1. **Un usuario de base de datos de solo lectura** con acceso solo a las tablas que la app necesita. No es negociable.
2. **sqlguardllm** entre el modelo y la base: forma, listas blancas, filtros por fila y límites.
3. **Tiempos máximos** en la base, contra consultas costosas.
4. **Auditoría** de cada SQL ejecutado y para quién.

Lo que no hace, y por qué, está en el [modelo de amenazas](docs/THREAT_MODEL.md).

## Con tu stack

sqlguardllm va donde tu app ejecuta el SQL que escribió el modelo. **[Recetas](docs/RECIPES.md)** con código ejecutable y probado (en inglés): un envoltorio genérico de `execute()` (DB-API y SQLAlchemy), LangChain, LlamaIndex, Vanna y MCP. Ver también [docs/INTEGRATIONS.md](docs/INTEGRATIONS.md).

Para los ejemplos con `policy.yaml`, instala `pip install "sqlguardllm[yaml]"`.

La herramienta de línea de comandos sirve en CI y para probar políticas. Sale con 0 si la consulta se permite (e imprime el SQL reescrito), 1 si se rechaza (e imprime las violaciones) y 2 ante un error de uso o de la política:

```bash
sqlguardllm check --policy policy.yaml --context '{"user": {"branches": [1, 2]}}' \
  "SELECT * FROM invoices"
echo "SELECT …" | sqlguardllm check --policy policy.yaml --format json --language es -
```

Los archivos de política tienen un [JSON Schema](schema/policy.schema.json) para autocompletar en VS Code y otros editores. En CI, `sqlguardllm test` ejecuta las [consultas que tu política debe permitir o rechazar](docs/es/quickstart.md#prueba-una-política-en-ci) y `sqlguardllm lint` [avisa de políticas válidas pero probablemente inseguras](docs/es/quickstart.md#revisa-una-política-con-lint), como una columna `tenant_id` sin filtro por fila.

**Servidor MCP:** `sqlguardllm mcp` le da a Claude Desktop, Cursor y VS Code una herramienta de base de datos que no puede escribir, ver datos ocultos ni saltarse los filtros por fila; configuración lista para copiar en [docs/MCP.md](docs/MCP.md).

**Servidor HTTP:** `sqlguardllm serve` expone `POST /v1/check` y `/v1/explain` como sidecar para cualquier lenguaje; el [Dockerfile](Dockerfile) construye una imagen (todavía no hay una publicada). Ver [docs/SERVER.md](docs/SERVER.md).

## Otros lenguajes

Un motor, varios clientes. El motor es de Python porque está construido sobre [sqlglot](https://github.com/tobymao/sqlglot), que solo existe en Python, y tres motores en tres lenguajes podrían comportarse distinto, que en una librería de seguridad es lo mismo que un hueco. Los demás lenguajes llaman al mismo motor a través de `sqlguardllm serve`, y cada caso del corpus de ataques tiene que recibir la misma respuesta de Python, del servidor, del cliente de Node.js y del cliente .NET ([conformidad](docs/CONFORMANCE.md)).

- **Node.js / TypeScript:** `npm install sqlguardllm` ([`clients/node`](clients/node/README.md)): sin dependencias, ESM y CJS, falla cerrado.
- **.NET:** `dotnet add package SqlGuardLlm --prerelease` ([`clients/dotnet`](clients/dotnet/README.md)), en NuGet desde la 0.5.0-alpha.2: net8.0 y net10.0, falla cerrado.
- **Cualquier otro lenguaje:** la [API HTTP](docs/SERVER.md), el [servidor MCP](docs/MCP.md) o la CLI.

Los pasos de instalación de cada lenguaje están en [Instalación](#instalación). Los paquetes de Node.js y .NET llevan el motor para linux-x64, linux-arm64, macOS (x64, arm64) y win-x64, así que funcionan sin Python y sin servidor; en otras plataformas usan el modo remoto.

## Playground: intenta romperlo

**[Abre el playground](https://jmmana.github.io/sqlguardllm/playground/)**: corre sqlguardllm **entero en tu navegador** con Pyodide y una base SQLite de demostración. Elige un rol, escribe el SQL más malicioso que se te ocurra y mira cómo se bloquea o se reescribe. Sin servidor y sin registro; cada intento se comparte con un enlace. Código en [`playground/`](playground/).

**[Acepta el reto: rompe el firewall](https://jmmana.github.io/sqlguardllm/playground/challenge/)**: cuatro niveles. Vence a dos guardias caseras y luego intenta pasar sqlguardllm. Un bypass verificado se reporta en privado y se reconoce en el [salón de la fama](docs/HALL_OF_FAME.md) después de la corrección.

## Roadmap

| Hito | Alcance |
|---|---|
| [**v0.1 · Core guard**](https://github.com/jmmana/sqlguardllm/milestone/1) | Validación de sentencia y solo lectura, listas blancas, columnas ocultas, funciones prohibidas, límite de filas, corpus adversarial |
| [**v0.2 · Row-level security & CLI**](https://github.com/jmmana/sqlguardllm/milestone/2) | Filtros por fila como tablas derivadas, archivos de política, CLI, matriz de dialectos, sitio de documentación, publicación en PyPI |
| [**v0.3 · More power**](https://github.com/jmmana/sqlguardllm/milestone/4) | Límites de complejidad, filtros obligatorios, enmascarado de datos personales, tablas de solo agregados (k-anonimato), esquema exacto leído de la base, políticas por rol, `explain()`, traducción de dialecto |
| [**v0.4 · MCP server**](https://github.com/jmmana/sqlguardllm/milestone/5) | Una herramienta de base de datos segura para Claude Desktop, Cursor y cualquier agente, con control de costo opcional |
| [**v0.5 · Ecosystem & playground**](https://github.com/jmmana/sqlguardllm/milestone/3) | Recetas de integración, playground en el navegador, presupuesto de rendimiento |
| [**Later · Node.js and .NET**](https://github.com/jmmana/sqlguardllm/milestone/6) | Un motor, varios clientes: modo servidor y clientes para npm y NuGet |

Detalle en [docs/ROADMAP.md](docs/ROADMAP.md).

## Contribuir

Las contribuciones son muy bienvenidas, y algunas de las más valiosas no requieren conocer el código a fondo:

- **Agregar casos de ataque** al corpus adversarial, sobre todo en los dialectos que conoces bien.
- **Ampliar las listas de funciones prohibidas** de tu motor de base de datos.
- **Traducir los mensajes** de las violaciones.
- **Cuestionar el diseño** en [Discussions](https://github.com/jmmana/sqlguardllm/discussions) antes de que la v0.1 congele la API.

Empieza por [CONTRIBUTING.md](CONTRIBUTING.md) y los [good first issues](https://github.com/jmmana/sqlguardllm/labels/good%20first%20issue). El proyecto sigue un [Código de conducta](CODE_OF_CONDUCT.md).

## Seguridad

Saltarse sqlguardllm es una vulnerabilidad de seguridad. **No abras un issue público:** repórtala en privado como explica [SECURITY.md](SECURITY.md).

## Licencia

[Apache-2.0](LICENSE) © 2026 Juan Castillo. sqlguardllm nació dentro de [ChatIApp](https://github.com/jmmana/ChatIApp), un chat open source que convierte preguntas de negocio en SQL seguro.
