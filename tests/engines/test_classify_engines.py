"""``classify --sample`` on a real PostgreSQL (#294): found by value, read-only, nothing printed."""

from __future__ import annotations

import io
import os
from collections.abc import Iterator
from uuid import uuid4

import pytest

from sqlguardllm.classes import _read_only, sample_values
from sqlguardllm.cli import main

sa = pytest.importorskip("sqlalchemy")
SECRETS = ["ana@acme.test", "4111111111111111", "002010077777777771"]


@pytest.fixture
def table() -> Iterator[tuple[str, str]]:
    url = os.environ.get("SQLGUARD_PG_URL")
    if not url:
        if os.environ.get("SQLGUARD_REQUIRE_ENGINES") == "1":
            pytest.fail("PostgreSQL: SQLGUARD_PG_URL not set")
        pytest.skip("PostgreSQL: SQLGUARD_PG_URL not set")
    name = f"sg_cls_{uuid4().hex[:12]}"
    engine = sa.create_engine(url)
    with engine.begin() as conn:
        conn.exec_driver_sql(
            f"CREATE TABLE public.{name} (id INT, contact TEXT, tarjeta TEXT, cta TEXT, n INT)"
        )
        for i, email in enumerate(["ana@acme.test", "luis@acme.test", "eva@acme.test"]):
            conn.exec_driver_sql(
                f"INSERT INTO public.{name} VALUES ({i}, '{email}', '4111111111111111', "
                f"'002010077777777771', {i})"
            )
    try:
        yield url, name
    finally:
        with engine.begin() as conn:
            conn.exec_driver_sql(f"DROP TABLE IF EXISTS public.{name}")
        engine.dispose()


def test_postgres_values_are_checked_and_classified(table: tuple[str, str]) -> None:
    url, name = table
    schema: dict[str, tuple[str, ...]] = {
        f"public.{name}": ("id", "contact", "tarjeta", "cta", "n")
    }
    found = sample_values(url, schema, set(), 50)
    assert found[f"public.{name}.contact"][0] == "email"
    assert found[f"public.{name}.tarjeta"][0] == "card_number"
    assert found[f"public.{name}.cta"][0] == "bank_account"
    assert f"public.{name}.id" not in found and f"public.{name}.n" not in found


def test_postgres_sampling_transaction_is_read_only_and_bounded_in_time(
    table: tuple[str, str],
) -> None:
    url, name = table
    engine = sa.create_engine(url)
    with engine.connect() as conn:
        _read_only(conn, sa.text)
        assert conn.execute(sa.text("SHOW transaction_read_only")).scalar() == "on"
        assert conn.execute(sa.text("SHOW statement_timeout")).scalar() == "5s"
        with pytest.raises(sa.exc.DBAPIError, match="read-only"):
            conn.execute(sa.text(f"DELETE FROM public.{name}"))
        conn.rollback()
    with engine.connect() as conn:  # the data is intact
        assert conn.execute(sa.text(f"SELECT COUNT(*) FROM public.{name}")).scalar() == 3
    engine.dispose()


def test_postgres_cli_never_prints_a_value(table: tuple[str, str]) -> None:
    url, name = table
    out, err = io.StringIO(), io.StringIO()
    code = main(
        ["classify", "--db", url, "--include", f"{name}", "--sample", "50"], stdout=out, stderr=err
    )
    assert code == 0, err.getvalue()
    assert f"{name}.contact: email" in out.getvalue()
    for secret in SECRETS:
        assert secret not in out.getvalue() + err.getvalue()
    password = sa.make_url(url).password
    assert not password or password not in out.getvalue() + err.getvalue()
