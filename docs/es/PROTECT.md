# Protege en un comando el servidor MCP de base de datos que ya usas

*English: [PROTECT.md](../PROTECT.md)*

```bash
pip install "sqlguardllm[mcp]"      # YAML, SQLAlchemy y el proxy; añade el driver de tu base de datos
sqlguardllm protect                 # simulacro: lo que encontró, la política borrador y el diff
sqlguardllm protect --apply         # escribe los archivos de política y mapa y la nueva config del cliente
sqlguardllm protect --undo          # restaura la copia de seguridad
```

`protect` busca en las configuraciones de tus clientes MCP, reconoce el servidor de base de datos que ejecutas, redacta una política a partir de la base de datos y cambia la entrada para que el cliente lance [`sqlguardllm proxy`](PROXY.md) con el comando original detrás.

## Qué hace

1. **Busca** las configuraciones de cliente que existan: Claude Desktop (`claude_desktop_config.json`), Cursor (`~/.cursor/mcp.json`, `.cursor/mcp.json`) y VS Code (`.vscode/mcp.json`, el `mcp.json` de usuario y `settings.json`). Los archivos que no son JSON plano (el `settings.json` de VS Code con comentarios) se informan y no se tocan.
2. **Reconoce** [dbhub](https://github.com/bytebase/dbhub) (`--dsn` o `DSN`), [Postgres MCP Pro](https://github.com/crystaldba/postgres-mcp) (URL como argumento o `DATABASE_URI`) y [MCP Toolbox for Databases](https://github.com/googleapis/mcp-toolbox) con la configuración `postgres` predefinida (variables `POSTGRES_*`). Cualquier otro servidor se informa y no se toca.
3. **Redacta una política** con `Policy.from_database()`: todas las tablas que encuentra, `max_rows: 100` y las columnas cuyo nombre parece personal o secreto, en español e inglés. Los secretos (`password`, `contrasena`, `token`, `api_key`, `card`/`tarjeta`, `iban`, `ssn`, `curp`...) quedan **ocultos**; los datos personales (`email`/`correo`, `phone`/`telefono`, `birth`/`nacimiento`, `address`/`direccion`...) quedan **enmascarados** (`redact`). Cada decisión se imprime con su motivo. Los nombres que solo describen un dato (`email_verified`, `token_count`) se omiten.
4. **Revisa con lint** el borrador con las mismas comprobaciones de `sqlguardllm lint --strict` y muestra los avisos. Una columna de inquilino como `branch_id` se informa, no se adivina: añade tú el filtro de fila.
5. **Reescribe** la entrada a `sqlguardllm proxy --policy P --map M -- <comando y argumentos originales>` y guarda una copia con marca de tiempo (`<config>.sqlguardllm-<hora>.bak`) al lado. El mapa expone solo la herramienta SQL del servidor (`execute_sql`, o `query` en Postgres MCP Pro); todo lo demás queda oculto y rechazado.

Los archivos de política y mapa van a `~/.config/sqlguardllm/protect/` (`--dir` lo cambia). Solo contienen nombres, nunca credenciales.

## Demo de 30 segundos

```text
$ sqlguardllm protect
Cursor: /home/ana/.cursor/mcp.json
  shop: recognised dbhub
    tables exposed (2): customers, invoices
    hidden  customers.password_hash: looks like a secret or an identifier (password); hidden
    masked  customers.email: looks like personal data (email); masked
    lint: clean (lint --strict would pass)
Dry run: nothing was written. Run `sqlguardllm protect --apply` to apply.
$ sqlguardllm protect --apply     # Wrote .../mcp.json (backup: mcp.json.sqlguardllm-20261201-101500.bak)
$ sqlguardllm protect --undo      # Restored .../mcp.json
```

(Es una transcripción de texto; aún no hay demo grabada. Los mensajes de la herramienta están en inglés.)

## Seguridad

- No se escribe nada sin `--apply`. `--undo` restaura la copia más reciente junto a cada config.
- Las contraseñas de los DSN, los parámetros `password=` y los valores de entorno que parecen secretos se enmascaran en toda salida, incluidos el diff y los mensajes de error. El único archivo que conserva las credenciales es la propia config del cliente, como antes.
- La política es un **punto de partida**: la salida lista cada tabla que expone. Revísala, añade filtros de fila y ejecuta `sqlguardllm lint --strict`.
- Ejecuta el upstream con un usuario de solo lectura. Reinicia el cliente tras aplicar.
- La base de datos debe ser accesible desde donde ejecutas `protect`, con su driver instalado (por ejemplo `psycopg`).
- MCP Toolbox: el mapa de [`examples/proxy/mcp-toolbox.yaml`](https://github.com/jmmana/sqlguardllm/tree/main/examples/proxy/mcp-toolbox.yaml) usa `execute_sql` con el argumento `sql`, comprobado contra el código de Toolbox v1.18.0, no con una ejecución real.
