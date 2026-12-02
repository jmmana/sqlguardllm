"""Signed identities over MCP HTTP, on SQLite locally and PostgreSQL in the engines job."""

import json
import os
import time
from uuid import uuid4

import anyio
import httpx2
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from mcp import Client
from mcp.client.auth.utils import (
    extract_resource_metadata_from_www_auth,
    handle_protected_resource_response,
)
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import create_engine, text

from sqlguardllm import Policy
from sqlguardllm.auth import AuthError, OIDCVerifier
from sqlguardllm.mcp_server import create_server

ISSUER = "https://id.example/realms/customers"
RESOURCE = "http://localhost:8000/mcp"


@pytest.fixture
def signing():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    keys = json.dumps({"keys": [dict(jwk, kid="one")]}).encode()
    verifier = OIDCVerifier(
        ISSUER, RESOURCE, jwks_uri=ISSUER + "/keys", http_get=lambda url, timeout: keys, leeway=0
    )

    def issue(subject, **claims):
        values = dict(iss=ISSUER, aud=RESOURCE, sub=subject, exp=int(time.time()) + 120)
        return jwt.encode(values | claims, key, algorithm="RS256", headers={"kid": "one"})

    return verifier, issue


def test_rejects_invalid_credentials(signing):
    verifier, issue = signing
    for override in ({"iss": "other"}, {"aud": "other"}, {"exp": 1}, {"nbf": time.time() + 3600}):
        with pytest.raises(AuthError):
            verifier.verify(issue("alice", **override))
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    claims = {"sub": "alice", "aud": RESOURCE, "iss": ISSUER, "exp": time.time() + 120}
    with pytest.raises(AuthError):
        verifier.verify(jwt.encode(claims, other, algorithm="RS256", headers={"kid": "one"}))


@pytest.mark.parametrize("dialect", ["sqlite", "postgres"])
def test_tenant_query_and_discovery(signing, tmp_path, dialect):
    url = (
        os.environ.get("SQLGUARD_PG_URL")
        if dialect == "postgres"
        else f"sqlite:///{tmp_path}/rows.db"
    )
    if not url:
        if os.environ.get("SQLGUARD_REQUIRE_ENGINES") == "1":
            pytest.fail("SQLGUARD_PG_URL required")
        pytest.skip("SQLGUARD_PG_URL not configured")
    engine = create_engine(url)
    name = "oidc_" + uuid4().hex
    policy = Policy(
        dialect=dialect,
        tables={name},
        row_filters={name: "org_id = {user.tenant_id}"},
        context_from_claims={"user.tenant_id": "org_id"},
    )
    verifier, issue = signing
    server = create_server(policy, engine, auth=verifier, resource_url=RESOURCE)
    app = server.streamable_http_app()

    async def run():
        async with (
            app.router.lifespan_context(app),
            httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url=RESOURCE) as http,
        ):
            response = await http.post(RESOURCE)
            assert response.status_code == 401
            location = extract_resource_metadata_from_www_auth(response)
            assert location
            metadata = await handle_protected_resource_response(await http.get(location))
            assert metadata and str(metadata.resource) == RESOURCE
            assert ISSUER in [str(i) for i in metadata.authorization_servers]
            for subject, claims in [
                ("alice", {"org_id": 1}),
                ("bob", {"org_id": 2}),
                ("missing", {}),
            ]:
                http.headers["authorization"] = "Bearer " + issue(subject, **claims)
                async with Client(streamable_http_client(RESOURCE, http_client=http)) as client:
                    result = await client.call_tool("query", {"sql": f"SELECT org_id FROM {name}"})
                if claims:
                    assert not result.is_error and result.structured_content["rows"] == [
                        [claims["org_id"]]
                    ]
                else:
                    assert result.is_error and "missing_context" in str(result.content)

    try:
        with engine.begin() as conn:
            conn.execute(text(f"CREATE TABLE {name} (org_id INTEGER)"))
            conn.execute(text(f"INSERT INTO {name} VALUES (1),(2)"))
        anyio.run(run)
    finally:
        engine.dispose()  # discard read-only query connections before fixture cleanup
        with engine.begin() as conn:
            conn.execute(text(f"DROP TABLE IF EXISTS {name}"))
        engine.dispose()
