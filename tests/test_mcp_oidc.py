"""Per-user identity over real streamable HTTP (#218): two users, one server, different rows.

The issuer is a tiny local HTTP server that publishes a JWKS; the MCP server runs in a
subprocess. The same test runs on PostgreSQL when SQLGUARD_PG_URL is set (the engines CI job).
"""

from __future__ import annotations

import http.server
import json
import os
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import anyio
import httpx2
import pytest

jwt = pytest.importorskip("jwt")
sa = pytest.importorskip("sqlalchemy")
from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402
from mcp import Client  # noqa: E402
from mcp.client.streamable_http import streamable_http_client  # noqa: E402
from mcp.types import CallToolResult, TextContent  # noqa: E402

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)

SERVER = """
import os
import uvicorn
from sqlguardllm import Policy, PolicySet
from sqlguardllm.auth import OIDCVerifier
from sqlguardllm.mcp_server import create_server

base = {{
    "dialect": os.environ["DIALECT"],
    "tables": ["sg_invoices"],
    "row_filters": {{"sg_invoices": "org_id = {{user.org_id}}"}},
    "context_from_claims": {{"user.org_id": "org_id", "role": "role"}},
}}
pset = PolicySet.from_dict(
    {{"base": base, "roles": {{"reader": {{}}, "limited": {{"max_rows": 1}}}}}}
)
verifier = OIDCVerifier("http://127.0.0.1:{issuer_port}", "https://mcp.example.com/mcp")
server = create_server(
    pset.for_role("reader"),
    os.environ["DB_URL"],
    auth=verifier,
    resource_url="https://mcp.example.com/mcp",
    policy_set=pset,
    default_role="reader",
)
uvicorn.run(server.streamable_http_app(), host="127.0.0.1", port={port}, log_level="warning")
"""


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def wait_for(port: int) -> None:
    for _ in range(120):
        try:
            socket.create_connection(("127.0.0.1", port), 0.5).close()
            return
        except OSError:
            time.sleep(0.25)
    pytest.fail("the server did not start")


@pytest.fixture
def issuer() -> Iterator[str]:
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key()))
    jwk.update(kid="k1", use="sig", alg="RS256")
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    documents = {
        "/.well-known/openid-configuration": {"issuer": base, "jwks_uri": f"{base}/certs"},
        "/certs": {"keys": [jwk]},
    }

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            body = json.dumps(documents.get(self.path, {})).encode()
            self.send_response(200 if self.path in documents else 404)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: Any) -> None:
            pass

    httpd = http.server.HTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield base
    httpd.shutdown()


def engines(tmp_path: Path) -> list[Any]:
    out: list[Any] = [pytest.param(f"sqlite:///{tmp_path / 's.db'}", "sqlite", id="sqlite")]
    pg = os.environ.get("SQLGUARD_PG_URL")
    out.append(
        pytest.param(
            pg,
            "postgres",
            id="postgres",
            marks=[] if pg else pytest.mark.skip(reason="SQLGUARD_PG_URL not set"),
        )
    )
    return out


@pytest.fixture(params=["sqlite", "postgres"])
def database(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[tuple[str, str]]:
    if request.param == "sqlite":
        url, dialect = f"sqlite:///{tmp_path / 's.db'}", "sqlite"
    else:
        url, dialect = os.environ.get("SQLGUARD_PG_URL", ""), "postgres"
        if not url:
            if os.environ.get("SQLGUARD_REQUIRE_ENGINES") == "1":
                pytest.fail("SQLGUARD_PG_URL not set")
            pytest.skip("SQLGUARD_PG_URL not set")
    engine = sa.create_engine(url, isolation_level="AUTOCOMMIT")
    with engine.connect() as conn:
        conn.execute(sa.text("DROP TABLE IF EXISTS sg_invoices"))
        conn.execute(sa.text("CREATE TABLE sg_invoices (id INTEGER, org_id INTEGER, memo TEXT)"))
        conn.execute(sa.text("INSERT INTO sg_invoices VALUES (1, 1, 'acme-a'), (2, 1, 'acme-b')"))
        conn.execute(sa.text("INSERT INTO sg_invoices VALUES (3, 2, 'globex-a')"))
    yield url, dialect
    with engine.connect() as conn:
        conn.execute(sa.text("DROP TABLE IF EXISTS sg_invoices"))
    engine.dispose()


@pytest.fixture
def url(issuer: str, database: tuple[str, str]) -> Iterator[str]:
    db_url, dialect = database
    port = free_port()
    code = SERVER.format(issuer_port=issuer.rsplit(":", 1)[1], port=port)
    proc = subprocess.Popen(
        [sys.executable, "-c", code],
        env={**os.environ, "DB_URL": db_url, "DIALECT": dialect},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        wait_for(port)
        yield f"http://127.0.0.1:{port}/mcp"
    finally:
        proc.terminate()
        proc.wait(timeout=20)


def token(issuer: str, **overrides: Any) -> str:
    now = int(time.time())
    payload = {
        "iss": issuer,
        "aud": "https://mcp.example.com/mcp",
        "sub": "u-1",
        "exp": now + 600,
        "org_id": 1,
        "role": "reader",
        **overrides,
    }
    payload = {k: v for k, v in payload.items() if v is not None}
    return str(jwt.encode(payload, KEY, algorithm="RS256", headers={"kid": "k1"}))


def text(result: CallToolResult) -> str:
    return "".join(b.text for b in result.content if isinstance(b, TextContent))


def run_query(url: str, bearer: str, sql: str = "SELECT memo FROM sg_invoices ORDER BY id") -> str:
    async def go() -> str:
        with anyio.fail_after(60):
            http = httpx2.AsyncClient(headers={"Authorization": f"Bearer {bearer}"})
            async with http:
                transport = streamable_http_client(url, http_client=http)
                async with Client(transport, mode="legacy") as client:
                    return text(await client.call_tool("query", {"sql": sql}))

    return anyio.run(go)


def test_two_users_get_different_rows_from_the_same_query(url: str, issuer: str) -> None:
    acme = run_query(url, token(issuer, sub="alice", org_id=1))
    globex = run_query(url, token(issuer, sub="bob", org_id=2))
    assert "acme-a" in acme and "acme-b" in acme and "globex" not in acme
    assert "globex-a" in globex and "acme" not in globex


def test_context_can_not_come_from_the_model(url: str, issuer: str) -> None:
    out = run_query(url, token(issuer, org_id=1), "SELECT memo FROM sg_invoices WHERE org_id = 2")
    assert "globex" not in out


def test_a_missing_claim_fails_closed(url: str, issuer: str) -> None:
    out = run_query(url, token(issuer, org_id=None))
    assert "missing_context" in out and "acme" not in out


def test_the_role_claim_selects_the_policy_set_role(url: str, issuer: str) -> None:
    out = run_query(url, token(issuer, role="limited"))
    assert "acme-a" in out and "acme-b" not in out  # max_rows 1
    denied = run_query(url, token(issuer, role="nobody"))
    assert "no access" in denied and "acme" not in denied


def test_requests_without_a_valid_token_get_401_and_metadata(url: str, issuer: str) -> None:
    base = url.rsplit("/mcp", 1)[0]
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    headers = {"Accept": "application/json, text/event-stream"}
    bad = [
        {},
        {"Authorization": "Bearer not-a-jwt"},
        {"Authorization": f"Bearer {token(issuer, iss='https://evil.example.com')}"},
        {"Authorization": f"Bearer {token(issuer, aud='someone-else')}"},
        {"Authorization": f"Bearer {token(issuer, exp=int(time.time()) - 900)}"},
    ]
    for extra in bad:
        reply = httpx2.post(url, json=body, headers={**headers, **extra})
        assert reply.status_code == 401
        challenge = reply.headers["www-authenticate"]
        assert "resource_metadata=" in challenge and "oauth-protected-resource" in challenge
    meta = httpx2.get(f"{base}/.well-known/oauth-protected-resource/mcp").json()
    assert meta["resource"].rstrip("/") == "https://mcp.example.com/mcp"
    assert [s.rstrip("/") for s in meta["authorization_servers"]] == [issuer]
