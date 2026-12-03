"""`advice` and `data_classes` in an explanation are the same in process, over stdio and HTTP."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from sqlguardllm import Guard, Policy
from sqlguardllm.server import make_server

SCHEMA = json.loads(
    (Path(__file__).parents[2] / "schema" / "protocol" / "protocol.schema.json").read_text("utf-8")
)
POLICY: dict[str, Any] = {
    "dialect": "postgres",
    "tables": ["orders", "customers"],
    "schema": {"orders": ["id", "total", "customer_id"], "customers": ["id", "name", "email"]},
    "data_classes": {"email": {"action": "mask", "strategy": "partial"}},
    "column_classes": {"customers.email": "email"},
    "advice": {"warn_below": 90},
}
SQL = (
    "SELECT o.id, c.email FROM orders o JOIN customers c ON c.id = o.customer_id "
    "WHERE UPPER(c.name) = 'A'"
)


def in_process() -> dict[str, Any]:
    return Guard(Policy.from_dict(POLICY)).explain(SQL).to_dict()


def over_stdio() -> dict[str, Any]:
    proc = subprocess.Popen(
        [sys.executable, "-m", "sqlguardllm", "engine", "--stdio"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
    )
    assert proc.stdin is not None and proc.stdout is not None

    def call(message: dict[str, Any]) -> dict[str, Any]:
        proc.stdin.write(json.dumps(message) + "\n")  # type: ignore[union-attr]
        proc.stdin.flush()  # type: ignore[union-attr]
        return json.loads(proc.stdout.readline())  # type: ignore[union-attr,no-any-return]

    handle = call({"id": 0, "type": "load_policy", "policy": POLICY})["handle"]
    reply = call({"id": 1, "type": "explain", "handle": handle, "sql": SQL, "context": None})
    proc.stdin.close()
    assert proc.wait(timeout=30) == 0
    proc.stdout.close()
    return reply["result"]  # type: ignore[no-any-return]


def over_http() -> dict[str, Any]:
    server = make_server(Guard(Policy.from_dict(POLICY)), port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/v1/explain"
        body = json.dumps({"sql": SQL, "context": None}).encode()
        request = urllib.request.Request(url, body, {"Content-Type": "application/json"})
        with urllib.request.urlopen(request) as response:
            return json.load(response)  # type: ignore[no-any-return]
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture(scope="module")
def answers() -> dict[str, dict[str, Any]]:
    return {"process": in_process(), "stdio": over_stdio(), "http": over_http()}


def test_the_three_transports_agree(answers: dict[str, dict[str, Any]]) -> None:
    for name in ("process", "stdio"):
        assert answers[name] == answers["http"], name


def test_the_extras_are_there_and_make_sense(answers: dict[str, dict[str, Any]]) -> None:
    got = answers["http"]
    assert got["data_classes"] == {"email": ["customers.email"]}
    advice = got["advice"]
    assert advice["score"] < 100 and advice["warn"] is True
    assert "function-on-filtered-column" in {f["code"] for f in advice["findings"]}
    assert advice["tables"]["customers"]["filtered"] == ["name"]
    assert advice["tables"]["orders"]["joined"] == ["customer_id"]


def test_the_extras_follow_the_published_schema(answers: dict[str, dict[str, Any]]) -> None:
    schema = SCHEMA["$defs"]["ExplainResult"]
    got = answers["http"]
    assert set(schema["required"]) <= set(got)
    assert {"advice", "data_classes"} <= set(schema["properties"])
    assert set(schema["properties"]["advice"]["required"]) <= set(got["advice"])
    try:
        import jsonschema  # noqa: PLC0415 - stronger check when it is installed
    except ImportError:
        return
    jsonschema.validate(got, {**schema, "$defs": SCHEMA["$defs"]})


def test_without_the_policy_sections_the_fields_are_absent() -> None:
    plain = {
        k: v for k, v in POLICY.items() if k not in ("data_classes", "column_classes", "advice")
    }
    got = Guard(Policy.from_dict(plain)).explain(SQL).to_dict()
    assert "advice" not in got and "data_classes" not in got
