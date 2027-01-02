from __future__ import annotations

import http.client
import io
import json
import socket
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from sqlguardllm import __version__, cli
from sqlguardllm import server as server_module
from sqlguardllm.guard import Guard
from sqlguardllm.policy import Policy
from sqlguardllm.server import GuardServer, make_server

POLICY = Path(__file__).parents[1] / "examples" / "policy.yaml"
CTX = {"user": {"branches": [1, 2]}}


def _start(token: str | None) -> Iterator[GuardServer]:
    server = make_server(Guard(Policy.from_file(POLICY)), "127.0.0.1", 0, token)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()
    thread.join()


@pytest.fixture(scope="module")
def server() -> Iterator[GuardServer]:
    yield from _start(None)


@pytest.fixture(scope="module")
def secured() -> Iterator[GuardServer]:
    yield from _start("s3cret")


def call(  # noqa: PLR0917
    srv: GuardServer,
    method: str,
    path: str,
    body: Any = None,
    headers: dict[str, str] | None = None,
    raw: bytes | None = None,
) -> tuple[int, str, Any]:
    conn = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=10)
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    conn.request(method, path, body=data, headers=headers or {})
    resp = conn.getresponse()
    payload = json.loads(resp.read())
    ctype = resp.getheader("Content-Type") or ""
    conn.close()
    return resp.status, ctype, payload


def test_health(server: GuardServer) -> None:
    status, ctype, body = call(server, "GET", "/v1/health")
    assert status == 200
    assert ctype == "application/json; charset=utf-8"
    assert body == {"status": "ok", "version": __version__}


def test_check_allowed_and_rejected(server: GuardServer) -> None:
    ok = call(server, "POST", "/v1/check", {"sql": "SELECT id FROM invoices", "context": CTX})[2]
    assert ok["ok"] is True
    assert "branch_id IN (1, 2)" in ok["sql"]
    assert ok["tables"] == ["invoices"]
    assert ok["violations"] == []
    status, _, bad = call(server, "POST", "/v1/check", {"sql": "DROP TABLE invoices"})
    assert status == 200
    assert bad["ok"] is False
    assert bad["sql"] is None
    assert bad["violations"][0].keys() == {"code", "message", "detail", "fix"}
    assert bad["violations"][0]["fix"] == (
        "Use a read-only SELECT if the request only needs to retrieve data."
    )


def test_explain(server: GuardServer) -> None:
    status, _, body = call(
        server, "POST", "/v1/explain", {"sql": "SELECT id FROM invoices", "context": None}
    )
    assert status == 200
    assert "ok" in body


@pytest.mark.parametrize(
    "raw",
    [b"not json", b"[]", b'{"sql": 1}', b'{"context": {}}', b'{"sql": "x", "context": [1]}'],
)
def test_bad_requests(server: GuardServer, raw: bytes) -> None:
    status, ctype, body = call(server, "POST", "/v1/check", raw=raw)
    assert status == 400
    assert ctype == "application/json; charset=utf-8"
    assert body["error"]["code"] == "bad_request"


def test_error_never_echoes_context(server: GuardServer) -> None:
    raw = b'{"sql": 5, "context": {"user": "TOPSECRET"}}'
    _, _, body = call(server, "POST", "/v1/check", raw=raw)
    assert "TOPSECRET" not in json.dumps(body)


def test_not_found_and_method(server: GuardServer) -> None:
    assert call(server, "GET", "/nope")[0] == 404
    assert call(server, "POST", "/nope", {"sql": "x"})[0] == 404
    assert call(server, "GET", "/v1/check")[0] == 405
    assert call(server, "POST", "/v1/health", {})[0] == 405
    assert call(server, "DELETE", "/v1/check")[0] == 405


def test_body_over_one_mib(server: GuardServer) -> None:
    big = json.dumps({"sql": "SELECT 1 -- " + "a" * (1024 * 1024)}).encode()
    status, _, body = call(server, "POST", "/v1/check", raw=big)
    assert status == 413
    assert "error" in body


def test_auth(secured: GuardServer) -> None:
    body = {"sql": "SELECT id FROM invoices", "context": CTX}
    assert call(secured, "GET", "/v1/health")[0] == 200
    assert call(secured, "POST", "/v1/check", body)[0] == 401
    wrong = {"Authorization": "Bearer nope"}
    assert call(secured, "POST", "/v1/check", body, wrong)[0] == 401
    assert call(secured, "POST", "/v1/explain", body, {"Authorization": "s3cret"})[0] == 401
    status, _, out = call(secured, "POST", "/v1/check", body, {"Authorization": "Bearer s3cret"})
    assert status == 200
    assert out["ok"] is True
    assert call(secured, "GET", "/nope")[0] == 401


def test_concurrent_requests(server: GuardServer) -> None:
    def one(i: int) -> tuple[int, bool]:
        sql = "SELECT id FROM invoices" if i % 2 else "DELETE FROM invoices"
        status, _, body = call(server, "POST", "/v1/check", {"sql": sql, "context": CTX})
        return status, body["ok"]

    with ThreadPoolExecutor(20) as pool:
        results = list(pool.map(one, range(40)))
    assert all(status == 200 for status, _ in results)
    assert [ok for _, ok in results] == [bool(i % 2) for i in range(40)]


def _read_all(sock: socket.socket) -> bytes:
    data = b""
    while chunk := sock.recv(65536):
        data += chunk
    return data


@pytest.mark.parametrize(
    "sent",
    [
        b"",
        b"POST /v1/check HTTP/1.1\r\n",
        b"POST /v1/check HTTP/1.1\r\nContent-Length: 50\r\n\r\n{",
    ],
)
def test_silent_connection_is_closed(
    monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str], sent: bytes
) -> None:
    assert server_module._Handler.timeout == 30
    monkeypatch.setattr(server_module._Handler, "timeout", 0.2)
    running = _start(None)
    srv = next(running)
    try:
        with socket.create_connection(("127.0.0.1", srv.server_address[1]), timeout=5) as sock:
            sock.sendall(sent)
            assert _read_all(sock) == b""
    finally:
        next(running, None)
    assert "Traceback" not in capfd.readouterr().err


def test_connections_above_the_limit_are_refused() -> None:
    srv = make_server(Guard(Policy.from_file(POLICY)), "127.0.0.1", 0, max_connections=2)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    address = ("127.0.0.1", srv.server_address[1])
    try:
        held = [socket.create_connection(address, timeout=5) for _ in range(2)]
        for _ in range(3):
            with socket.create_connection(address, timeout=5) as extra:
                reply = _read_all(extra)
                assert reply.startswith(b"HTTP/1.1 503 ")
                assert json.loads(reply.split(b"\r\n\r\n", 1)[1])["error"]["code"] == (
                    "too_many_connections"
                )
        for sock in held:
            sock.close()
        deadline = time.monotonic() + 5
        while True:  # the slots come back when the handler threads see the close
            try:
                assert call(srv, "GET", "/v1/health")[0] == 200
                break
            except (AssertionError, OSError, http.client.HTTPException):
                assert time.monotonic() < deadline
                time.sleep(0.02)
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join()


@pytest.mark.parametrize(
    ("host", "token", "warns"),
    [("0.0.0.0", None, True), ("0.0.0.0", "s3cret", False), ("127.0.0.1", None, False)],
)
def test_serve_warns_when_open_without_token(
    monkeypatch: pytest.MonkeyPatch, host: str, token: str | None, warns: bool
) -> None:
    monkeypatch.setattr(GuardServer, "serve_forever", lambda self: None)
    monkeypatch.setenv("SQLGUARD_TEST_TOKEN", token or "")
    argv = ["serve", "--policy", str(POLICY), "--host", host, "--port", "0"]
    if token:
        argv += ["--token-env", "SQLGUARD_TEST_TOKEN"]
    err = io.StringIO()
    assert cli.main(argv, stderr=err) == 0
    assert ("warning:" in err.getvalue()) is warns
    assert "s3cret" not in err.getvalue()


def test_serve_rejects_a_zero_limit() -> None:
    argv = ["serve", "--policy", str(POLICY), "--max-connections", "0"]
    assert cli.main(argv, stderr=io.StringIO()) == 2
