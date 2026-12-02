# A multi-tenant MCP server for your SaaS database

[Español](es/MCP_OIDC.md)

From a checkout with the experimental HTTP transport, configure a Keycloak realm with an audience mapper for the public MCP endpoint and an access-token claim mapper for the user's trusted organization ID. Give the MCP process a read-only database account through `DATABASE_URL`. Save this as `tenant.yaml`:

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

Forward HTTPS requests for the public MCP endpoint and its protected resource metadata to the loopback listener on port 8000. Configure the reverse proxy to send the upstream Host header as `127.0.0.1:8000`. The MCP client discovers the authorization server from the unauthenticated response's challenge. Each request needs a signed access token from the configured issuer for this audience. With the same query, callers whose `org_id` claims are 1 and 2 receive only their respective invoices. A missing tenant claim rejects the query with `missing_context`.

For role-specific policies, pass `--policy-set` and map `role` to a trusted scalar role claim in `base.context_from_claims`. Unknown or missing roles are refused. Audit events record the subject, and session taint follows that subject across calls. Keep the identity provider's signing keys and the database credentials under administrator control.
