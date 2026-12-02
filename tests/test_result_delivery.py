import pytest

from sqlguardllm.result_delivery import DeliveryDenied, Field, ResultPolicy


def test_trusted_role_controls_the_positional_release():
    support = ResultPolicy({"customers.email": "redact", "customers.id": "plain"})
    billing = ResultPolicy({"customers.email": "plain", "customers.id": "plain"})
    fields = [Field("x", "customers.email"), Field("x", "customers.id")]
    rows = [("private@example.test", 1)]
    assert support.protect(fields, ["x", "x"], rows) == [["***", 1]]
    assert billing.protect(fields, ["x", "x"], rows) == [list(rows[0])]
    for labels, data in [(["x"], rows), (["x", "y"], rows), (["x", "x"], [(1,)])]:
        with pytest.raises(DeliveryDenied, match=r"^result delivery denied$"):
            support.protect(fields, labels, data)
    hashed = ResultPolicy({"customers.email": "hash"})
    assert hashed.protect([Field("x", "customers.email", "hash")], ["x"], [("existing-hash",)]) == [
        ["existing-hash"]
    ]
