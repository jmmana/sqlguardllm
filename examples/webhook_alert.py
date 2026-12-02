"""Five access-policy denials in ten minutes. Set both environment variables first."""

import os

from sqlguardllm import AuditLog, Guard, Policy
from sqlguardllm.webhook import WebhookAlerts

alerts = WebhookAlerts(
    os.environ["ALERT_URL"],
    secret_env="ALERT_SECRET",
    codes=["table_not_allowed", "hidden_column"],
    threshold=5,
    window=600,
    cooldown=600,
)
try:
    sink = alerts.sink(tenant="synthetic-tenant", agent="demo-agent")
    guard = Guard(Policy(dialect="sqlite", tables={"invoices"}), audit=AuditLog(sink, include_sql="none"))
    for _ in range(5):
        guard.check("SELECT id FROM archive")
finally:
    alerts.close()
print(alerts.stats())
