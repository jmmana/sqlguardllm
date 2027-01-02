"""The starter policies of ``sqlguardllm init``."""

from __future__ import annotations

import io
import json
import sqlite3
from pathlib import Path

import pytest

from sqlguardllm import Guard, Policy, erp
from sqlguardllm.cli import main
from sqlguardllm.result import PolicyError


def init(*args: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    return main(["init", *args], stdout=out, stderr=err), out.getvalue(), err.getvalue()


@pytest.mark.parametrize("name", erp.ERPS)
def test_every_table_answers_and_keeps_to_the_company(name: str) -> None:
    draft = erp.draft(name)
    guard = Guard(draft.to_policy())
    for table in draft.policy["tables"]:
        result = guard.check(f"SELECT COUNT(*) AS n FROM {table}", draft.erp.context)
        assert result.ok, (table, result.messages)
        assert bool(result.applied_filters) == (table in draft.policy.get("row_filters", {}))


@pytest.mark.parametrize("name", erp.ERPS)
def test_without_the_company_nothing_is_answered(name: str) -> None:
    draft = erp.draft(name)
    for table, rule in draft.policy.get("row_filters", {}).items():
        if "{" not in rule:  # only leaves out the rows marked as deleted
            continue
        assert not Guard(draft.to_policy()).check(f"SELECT COUNT(*) AS n FROM {table}", {}).ok


@pytest.mark.parametrize("name", erp.ERPS)
def test_hidden_columns_and_other_tables_stay_closed(name: str) -> None:
    draft = erp.draft(name)
    guard = Guard(draft.to_policy())
    for column in draft.policy.get("hidden_columns", []):
        table, _, field = column.rpartition(".")
        assert not guard.check(f"SELECT {field} FROM {table}", draft.erp.context).ok
    assert not guard.check("SELECT id FROM hr_payslip", draft.erp.context).ok


@pytest.mark.parametrize("name", erp.ERPS)
def test_whoever_works_in_two_companies_sees_both(name: str) -> None:
    draft = erp.draft(name)
    context = {**draft.erp.context, "company": ["C1", "C2"]}
    for table, rule in draft.policy.get("row_filters", {}).items():
        result = Guard(draft.to_policy()).check(f"SELECT COUNT(*) AS n FROM {table}", context)
        assert result.ok and ("{company}" not in rule or "('C1', 'C2')" in (result.sql or ""))


def test_deleted_rows_stay_out_of_protheus() -> None:
    filters = erp.draft("totvs-protheus", single_company=True).policy["row_filters"]
    assert set(filters.values()) == {"D_E_L_E_T_ = ' '"} and "SA1010" in filters
    draft = erp.draft("totvs-protheus")
    assert draft.policy["row_filters"]["SC5010"] == "C5_FILIAL IN ({company}) AND D_E_L_E_T_ = ' '"
    assert "SA1010" in draft.shared  # no branch of its own


def test_a_single_company_has_no_filters() -> None:
    policy = erp.draft("sap-business-one", single_company=True).policy
    assert "row_filters" not in policy
    assert Guard(Policy.from_dict(policy)).check("SELECT DocNum FROM OINV").ok


def test_the_prefix_names_the_tables_and_cannot_break_out() -> None:
    assert (
        "[Mi Empresa$Customer]" in erp.draft("dynamics-nav", prefix="Mi Empresa").policy["tables"]
    )
    assert erp.draft("totvs-protheus", prefix="99").policy["row_filters"]["SC5990"]
    for bad in ("x]; DROP", "a`b", 'a"b', "a'b", ""):
        with pytest.raises(PolicyError, match="prefix"):
            erp.draft("dynamics-nav", prefix=bad)
    with pytest.raises(PolicyError, match="no prefix"):
        erp.draft("odoo", prefix="x")


def test_what_the_database_lacks_is_left_out() -> None:
    found = {
        "ORDR": ["DocEntry", "BPLId"],
        "RDR1": ["DocEntry", "ItemCode"],
        "OPCH": ["DocEntry"],  # no branch: its lines go too
        "PCH1": ["DocEntry"],
        "INV1": ["DocEntry"],  # no OINV
        "OCRD": ["CardCode", "Password"],
    }
    draft = erp.draft("sap-business-one", found=found)
    assert draft.policy["tables"] == ["ORDR", "RDR1", "OCRD"]
    assert draft.policy["hidden_columns"] == ["OCRD.Password"]
    assert {"OPCH", "PCH1", "OINV", "INV1"} <= set(draft.missing)
    with pytest.raises(PolicyError, match="none of the tables"):
        erp.draft("sap-business-one", found={"other": ["id"]})


@pytest.fixture
def database(tmp_path: Path) -> Path:
    pytest.importorskip("sqlalchemy")
    path = tmp_path / "dolibarr.db"
    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE llx_facture (rowid INTEGER, entity INTEGER, total_ttc INTEGER);
            CREATE TABLE llx_facturedet (rowid INTEGER, fk_facture INTEGER, qty INTEGER);
            CREATE TABLE llx_user (rowid INTEGER, pass_crypted TEXT);
            INSERT INTO llx_facture VALUES (1, 1, 10), (2, 2, 70);
            INSERT INTO llx_facturedet VALUES (1, 1, 3), (2, 2, 9);
            """
        )
    connection.close()
    return path


def test_from_a_database_to_an_answer(database: Path, tmp_path: Path) -> None:
    target = tmp_path / "policy.json"
    code, out, err = init(
        "--erp", "dolibarr", "--db", f"sqlite:///{database}", "--output", str(target)
    )
    assert (code, out) == (0, ""), err
    assert "Left out" in err and "llx_societe" in err and "Try it" in err
    policy = json.loads(target.read_text(encoding="utf-8"))
    assert policy["tables"] == ["llx_facture", "llx_facturedet"]
    guard = Guard(Policy.from_dict({**policy, "dialect": "sqlite"}))
    result = guard.check("SELECT SUM(qty) FROM llx_facturedet", {"company": 1})
    assert result.sql
    connection = sqlite3.connect(database)
    assert connection.execute(result.sql).fetchall() == [(3,)]
    connection.close()


def test_only_the_tables_of_the_erp_are_read(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: dict[str, object] = {}

    def read(url: str, **options: object) -> tuple[dict[str, tuple[str, ...]], str]:
        asked.update(options)
        return {"APPS.ap_suppliers": ("vendor_id", "num_1099")}, "oracle"

    monkeypatch.setattr("sqlguardllm.introspect.read_database", read)
    code, out, err = init("--erp", "oracle-ebs", "--db", "oracle://x", "--output", "-")
    assert code == 0, err
    assert asked["schemas"] == ["APPS"]
    assert {"AP_SUPPLIERS", "ap_suppliers", "APPS.ap_suppliers"} <= set(asked["include"])  # type: ignore[call-overload]
    assert "AP_SUPPLIERS.NUM_1099" in out and "AP_INVOICES_ALL" in err
    assert "CRONUS International Ltd_$Customer" in erp.names("dynamics-nav")


def test_a_file_is_replaced_only_with_force(tmp_path: Path) -> None:
    target = tmp_path / "policy.json"
    target.write_text("mine", encoding="utf-8")
    code, _, err = init("--erp", "odoo", "--output", str(target))
    assert code == 2 and "--force" in err
    assert target.read_text(encoding="utf-8") == "mine"
    assert init("--erp", "odoo", "--output", str(target), "--force")[0] == 0
    assert json.loads(target.read_text(encoding="utf-8"))["dialect"] == "postgres"


def test_the_yaml_loads_and_is_all_that_stdout_has(tmp_path: Path) -> None:
    yaml = pytest.importorskip("yaml")
    code, out, err = init("--erp", "erpnext", "--output", "-")
    assert code == 0 and "no filter" in err and "Try it" not in err
    assert yaml.safe_load(out) == erp.draft("erpnext").policy
    target = tmp_path / "p.yaml"
    assert init("--erp", "erpnext", "--output", str(target))[0] == 0
    assert Guard(Policy.from_file(target)).check("SELECT name FROM `tabItem`").ok


def test_the_list_and_the_mistakes(tmp_path: Path) -> None:
    code, out, _ = init("--list")
    assert code == 0 and len(out.splitlines()) == len(erp.ERPS)
    code, _, err = init("--erp", "nope")
    assert code == 2 and "odoo" in err
    code, _, err = init("--erp", "odoo", "--output", str(tmp_path / "no" / "p.json"))
    assert code == 2 and "cannot write" in err
    secret = f"sqlite:///{tmp_path}/no/x.db?password=hunter2"
    code, _, err = init("--erp", "dolibarr", "--db", secret, "--output", str(tmp_path / "p.json"))
    assert code == 2 and "hunter2" not in err
    assert not (tmp_path / "p.json").exists()
