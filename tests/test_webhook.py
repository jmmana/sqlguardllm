import hashlib
import hmac
import http.client
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from sqlguardllm import AuditLog, Guard, Policy
from sqlguardllm.webhook import WebhookAlerts


def test_local_receiver_retry_isolation_and_signature(monkeypatch):
    received = []
    secret = "local-test-only-" * 3
    monkeypatch.setenv("TEST_WEBHOOK_SECRET", secret)
    # Use a plain local receiver; production only constructs verified HTTPS connections.
    monkeypatch.setattr(http.client, "HTTPSConnection", http.client.HTTPConnection)

    class Receiver(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            stamp = self.headers["X-SQLGuard-Timestamp"].encode()
            expected = (
                "v1=" + hmac.new(secret.encode(), stamp + b"." + body, hashlib.sha256).hexdigest()
            )
            received.append(
                (body, hmac.compare_digest(expected, self.headers["X-SQLGuard-Signature"]))
            )
            self.send_response(503 if len(received) == 1 else 204)
            self.end_headers()

    with HTTPServer(("127.0.0.1", 0), Receiver) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        alerts = WebhookAlerts(
            f"https://127.0.0.1:{server.server_port}/hook",
            secret_env="TEST_WEBHOOK_SECRET",
            codes=["table_not_allowed"],
            threshold=2,
        )
        try:
            policy = Policy(dialect="sqlite", tables={"public_table"})

            def guard(tenant):
                return Guard(
                    policy,
                    audit=AuditLog(
                        alerts.sink(tenant=tenant, agent="private-agent"), include_sql="none"
                    ),
                )

            first, second = guard("private-tenant"), guard("other")
            for g in [first, second, first, first, first]:
                assert not g.check("SELECT * FROM private_table").ok
            assert first.check("SELECT 1").ok
            assert not second.check("SELECT FROM").ok
        finally:
            alerts.close()
            server.shutdown()
            thread.join()
    assert alerts.stats() == {"sent": 1, "failed": 0, "dropped": 0}
    assert len(received) == 2 and received[0] == received[1] and received[0][1]
    body = received[0][0]
    data = json.loads(body)
    assert (
        data["count"] == 2 and data["rule"] == "table_not_allowed" and data["window_seconds"] == 600
    )
    assert set(data) == {"version", "event_id", "rule", "count", "window_seconds", "correlation_id"}
    assert b"private" not in body and secret.encode() not in body
