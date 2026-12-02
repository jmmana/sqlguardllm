"""Backend-selected result protection, with two synthetic roles and duplicate labels."""

from sqlguardllm.result_delivery import Field, ResultPolicy

policies = {
    "support": ResultPolicy({"customers.email": "redact", "customers.id": "plain"}),
    "billing": ResultPolicy({"customers.email": "plain", "customers.id": "plain"}),
}
fields = [Field("value", "customers.id"), Field("value", "customers.email")]
rows = [(1, "demo@example.org")]
for trusted_role in ("support", "billing"):
    print(trusted_role, policies[trusted_role].protect(fields, ["value", "value"], rows))
