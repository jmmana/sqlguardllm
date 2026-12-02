# Un servidor MCP multiinquilino para tu base de datos SaaS

[English](../MCP_OIDC.md)

Desde un clon con el transporte HTTP experimental, configura un realm de Keycloak con un mapeador de audiencia para el endpoint MCP público y otro que incluya en el token de acceso el identificador de organización verificado del usuario. Configura una cuenta de base de datos de solo lectura mediante `DATABASE_URL`. Guarda esta política en `tenant.yaml`:

```yaml
dialect: postgres
tables: [invoices]
row_filters: {invoices: "org_id = {user.tenant_id}"}
context_from_claims: {user.tenant_id: org_id}
```

```bash
uv run --extra mcp --extra oidc --with 'psycopg[binary]' sqlguardllm mcp \
  --http --auth oidc --issuer https://id.example/realms/customers \
  --audience https://db.example/mcp --resource-url https://db.example/mcp --policy tenant.yaml
```

Reenvía por un proxy inverso las peticiones HTTPS al endpoint MCP y a los metadatos del recurso protegido hacia el puerto local 8000. Configura la cabecera Host enviada al servicio como `127.0.0.1:8000`. El cliente MCP descubre el servidor de autorización a partir del desafío de la respuesta sin autenticar. Cada petición requiere un token de acceso firmado por el emisor para esa audiencia. Ante la misma consulta, los usuarios con `org_id` 1 y 2 reciben únicamente las facturas de su organización. Si falta el identificador, la consulta se rechaza con `missing_context`.

Para usar políticas por rol, pasa `--policy-set` y asigna `role` a un atributo escalar de confianza en `base.context_from_claims`. Los roles desconocidos o ausentes se rechazan. Los eventos de auditoría registran el sujeto y el estado de contaminación se conserva por sujeto entre llamadas. Las claves del proveedor de identidad y las credenciales de la base de datos quedan bajo control del administrador.
