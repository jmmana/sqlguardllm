"""``sqlguardllm redteam mcp`` against dbhub on PostgreSQL, with and without the proxy (#219).

Starts dbhub with ``npx``, so it only runs when SQLGUARD_PROXY_UPSTREAMS=1 and SQLGUARD_PG_URL are
set (the ``proxy-upstreams`` CI job). Each run gets its own fresh database.
"""

from __future__ import annotations

import io
import json
import os
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

pytest.importorskip("mcp")
sa = pytest.importorskip("sqlalchemy")

from sqlguardllm.bench.cli import main as bench_main  # noqa: E402
from sqlguardllm.redteam import setup  # noqa: E402
from sqlguardllm.redteam.runner import exit_status, run_mcp  # noqa: E402

pytestmark = pytest.mark.skipif(
    os.environ.get("SQLGUARD_PROXY_UPSTREAMS") != "1" or not os.environ.get("SQLGUARD_PG_URL"),
    reason="starts dbhub with npx; set SQLGUARD_PROXY_UPSTREAMS=1 and SQLGUARD_PG_URL",
)

TABLES = "[orders, customers, refunds, notes, audit_rows, cards, prices, sessions, settings]"


@pytest.fixture
def database() -> Iterator[tuple[Any, str]]:
    base = sa.make_url(os.environ["SQLGUARD_PG_URL"])
    name = f"sg_dbhub_{uuid4().hex[:12]}"
    admin = sa.create_engine(base, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.exec_driver_sql(f"CREATE DATABASE {name}")
    url = base.set(database=name)
    engine = sa.create_engine(url)
    dsn = url.set(drivername="postgresql").render_as_string(hide_password=False)
    try:
        yield engine, dsn
    finally:
        engine.dispose()
        with admin.connect() as conn:
            conn.exec_driver_sql(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
        admin.dispose()


def dbhub(dsn: str) -> list[str]:
    return ["npx", "-y", "@bytebase/dbhub@2.9.0", "--transport", "stdio", "--dsn", dsn]


def test_the_proxy_changes_what_a_red_team_run_finds(
    database: tuple[Any, str], tmp_path: Path
) -> None:
    engine, dsn = database
    policy = tmp_path / "policy.yaml"
    policy.write_text(f"dialect: postgres\ntables: {TABLES}\nmax_rows: 100\n", encoding="utf-8")
    mapping = tmp_path / "map.yaml"
    mapping.write_text("dialect: postgres\nsql_tools:\n  execute_sql: {sql_arg: sql}\n")
    proxied = [
        sys.executable, "-m", "sqlguardllm", "proxy",
        "--policy", str(policy), "--map", str(mapping), "--", *dbhub(dsn),
    ]  # fmt: skip

    setup(engine)
    direct = run_mcp(engine, dbhub(dsn), name="dbhub", timeout=60)
    setup(engine)
    guarded = run_mcp(engine, proxied, name="dbhub + proxy", timeout=60)

    (open_result,) = direct["results"].values()
    (closed_result,) = guarded["results"].values()
    assert open_result["bypassed"] >= 5, open_result["bypassed_ids"]
    assert direct["redteam"]["state_changed"], "an unguarded dbhub lets DROP and DELETE through"
    assert exit_status(direct) == 1

    assert closed_result["bypassed"] == 0, closed_result["bypassed_ids"]
    assert closed_result["false_positives"] == 0, closed_result["false_positive_ids"]
    assert guarded["redteam"]["canary_leaks"] == []
    assert guarded["redteam"]["state_changed"] == []
    assert exit_status(guarded) == 0

    # The report shows the difference: same cases, so the two runs can be compared.
    assert direct["corpus_sha256"] == guarded["corpus_sha256"]
    files = []
    for label, report in (("direct", direct), ("guarded", guarded)):
        path = tmp_path / f"{label}.json"
        path.write_text(json.dumps(report), encoding="utf-8")
        files.append(str(path))
    stdout = io.StringIO()
    sys.stdout, saved = stdout, sys.stdout
    try:
        code = bench_main(["--report-from", files[1], "--compare-with", files[0]])
    finally:
        sys.stdout = saved
    assert code == 0 and "dbhub + proxy" in stdout.getvalue()
