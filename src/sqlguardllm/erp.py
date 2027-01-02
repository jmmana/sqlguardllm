"""Starter policies for ERP databases: ``sqlguardllm init --erp odoo``.

Experimental: not covered by the 1.x stability guarantee (see docs/STABILITY.md); it may change in
a minor release.

Each one lists the tables people ask about, whose rows belong to one company, and the columns that
we know to be sensitive (some ERPs have none here: add yours). It is a start to review, not a
guarantee: every ERP is customized. Tables that are not listed stay closed.
"""

from __future__ import annotations

import json
import re
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlguardllm.policy import Policy
from sqlguardllm.result import PolicyError

_BC_APP = "437dbf0e-84ff-417a-965d-ed2bb9650972"  # Microsoft's Base Application
MAX_ROWS = 1000


@dataclass(frozen=True)
class Erp:
    """What we know of one ERP. ``tables`` maps each table to its filter, or ``None`` if shared."""

    title: str
    dialect: str
    tables: Mapping[str, str | None]
    hidden: tuple[str, ...] = ()
    default_schema: str | None = None
    notes: tuple[str, ...] = ()
    context: Mapping[str, Any] = field(default_factory=lambda: {"company": 1})
    prefix: str | None = None  # default of {prefix}, which the names of the tables start with
    company_in_name: bool = False  # or each company has a database or a schema of its own
    live: str | None = None  # the rows that are not marked as deleted, in every table


def _each(names: str, template: str | None) -> dict[str, str | None]:
    """The same filter for several tables, or ``None`` if their rows are shared."""
    return dict.fromkeys(names.split(), template)


def _lines(pairs: str, template: str) -> dict[str, str | None]:
    """``"INV1:OINV"``: the lines and the document that says whose they are."""
    split = (pair.split(":") for pair in pairs.split())
    return {child: template.replace("<parent>", parent) for child, parent in split}


def _business_one(quote: str) -> dict[str, str | None]:
    branch = f"{quote}BPLId{quote} IN ({{company}})"
    entry, code = f"{quote}DocEntry{quote}", f"{quote}WhsCode{quote}"
    return {
        **_each("OINV ORIN OQUT ORDR ODLN OPCH OPOR OPDN ORCT OVPM JDT1", branch),
        **_lines(
            "INV1:OINV RIN1:ORIN QUT1:OQUT RDR1:ORDR DLN1:ODLN PCH1:OPCH POR1:OPOR PDN1:OPDN",
            f"{entry} IN (SELECT {entry} FROM <parent>)",
        ),
        "OWHS": f"{quote}BPLid{quote} IN ({{company}})",
        "OITW": f"{code} IN (SELECT {code} FROM OWHS)",
        **_each("OCRD OCRG OITM OITB OSLP OACT OCTG", None),
    }


_B1_HIDDEN = (
    "OCRD.Password", "OCRD.CreditCard", "OCRD.CrCardNum", "OCRD.DflAccount", "OCRD.DflIBAN",
)  # fmt: skip
_B1_NOTES = (
    "{company} is the branch (BPLId). Without branches, each company has its own database:",
    "use --single-company, which leaves the filters out.",
    "OCRD.Balance, OITM.OnHand and OACT.CurrTotal are totals of all the branches:",
    "add them to hidden_columns if a branch must not see them.",
)


def _hana(names: Iterable[str]) -> tuple[str, ...]:
    return tuple('"' + name.replace(".", '"."') + '"' for name in names)


_ODOO = "company_id IN ({company})"
_ODOO_SHARED = "(company_id IS NULL OR company_id IN ({company}))"  # empty: every company sees it

_ERPNEXT = {
    "Sales Invoice": "Sales Invoice Item", "Purchase Invoice": "Purchase Invoice Item",
    "Sales Order": "Sales Order Item", "Purchase Order": "Purchase Order Item",
    "Delivery Note": "Delivery Note Item",
}  # fmt: skip


def _bc(names: str, suffix: str) -> dict[str, str | None]:
    return dict.fromkeys((f"[{{prefix}}${name}{suffix}]" for name in names.split("|")), None)


_BC_TABLES = (
    "Customer|Vendor|Item|G_L Account|G_L Entry|Cust_ Ledger Entry|Detailed Cust_ Ledg_ Entry"
    "|Vendor Ledger Entry|Detailed Vendor Ledg_ Entry|Item Ledger Entry|Value Entry|Location"
    "|Sales Header|Sales Line|Sales Invoice Header|Sales Invoice Line|Sales Cr_Memo Header"
    "|Sales Cr_Memo Line|Purchase Header|Purchase Line|Purch_ Inv_ Header|Purch_ Inv_ Line"
)
_BC_NOTES = (
    "The company is part of the name of every table: only the tables of yours are listed,",
    "so the others stay closed. There is no context to pass.",
)


def _by_letters(names: str, column: str) -> dict[str, str | None]:
    """Protheus and JD Edwards start each column with letters of its table: ``F4211:SD``."""
    split = (pair.split(":") for pair in names.split())
    return {table: f"{letters}{column} IN ({{company}})" for table, letters in split}


ERPS: dict[str, Erp] = {
    "odoo": Erp(
        "Odoo",
        "postgres",
        {
            **_each(
                "sale_order sale_order_line account_move account_move_line account_journal "
                "purchase_order purchase_order_line stock_quant stock_move stock_picking "
                "stock_warehouse",
                _ODOO,
            ),
            **_each("res_partner product_template crm_lead stock_location", _ODOO_SHARED),
            "product_product": "product_tmpl_id IN (SELECT id FROM product_template)",
            "res_company": "id IN ({company})",
            "res_users": _ODOO,
            **_each("product_category account_account uom_uom res_currency res_country", None),
        },
        (
            "res_partner.signup_token",
            "res_users.password",
            "res_users.totp_secret",
            "res_users.oauth_access_token",
        ),
        "public",
    ),
    "sap-business-one": Erp(
        "SAP Business One on SQL Server",
        "tsql",
        _business_one(""),
        _B1_HIDDEN,
        "dbo",
        _B1_NOTES,
    ),
    "sap-business-one-hana": Erp(
        "SAP Business One on SAP HANA",
        "hana",
        _business_one('"'),
        _hana(_B1_HIDDEN),
        None,
        (*_B1_NOTES, "Set default_schema to the schema of your company, such as SBODEMOUS."),
    ),
    "sap-s4hana": Erp(
        "SAP S/4HANA",
        "hana",
        {
            "ACDOCA": '"RCLNT" = {client} AND "RBUKRS" IN ({company})',
            **_each(
                "BKPF BSEG EKKO EKPO VBRK KNB1 LFB1 T001",
                '"MANDT" = {client} AND "BUKRS" IN ({company})',
            ),
            "VBAK": '"MANDT" = {client} AND "BUKRS_VF" IN ({company})',
            **_lines(
                "VBAP:VBAK VBRP:VBRK",
                '"MANDT" = {client} AND "VBELN" IN (SELECT "VBELN" FROM <parent>)',
            ),
            **_each("KNA1 LFA1 MARA MAKT", '"MANDT" = {client}'),
        },
        (),
        "SAPHANADB",
        (
            "{client} is the SAP client (MANDT) and {company} the company code (BUKRS).",
            "Not run on a real database yet: check it against yours first.",
        ),
        {"client": "100", "company": "1000"},
    ),
    "dynamics-365-business-central": Erp(
        "Dynamics 365 Business Central",
        "tsql",
        _bc(_BC_TABLES, f"${_BC_APP}"),
        (),
        "dbo",
        _BC_NOTES,
        {},
        "CRONUS International Ltd_",
        company_in_name=True,
    ),
    "dynamics-nav": Erp(
        "Dynamics NAV",
        "tsql",
        _bc(_BC_TABLES, ""),
        (),
        "dbo",
        _BC_NOTES,
        {},
        "CRONUS International Ltd_",
        company_in_name=True,
    ),
    "dynamics-365-finance": Erp(
        "Dynamics 365 Finance & Operations and AX",
        "tsql",
        {
            **_each(
                "CUSTTABLE CUSTTRANS CUSTINVOICEJOUR CUSTINVOICETRANS SALESTABLE SALESLINE "
                "VENDTABLE VENDTRANS VENDINVOICEJOUR VENDINVOICETRANS PURCHTABLE PURCHLINE "
                "INVENTTABLE INVENTSUM INVENTDIM INVENTTRANS INVENTLOCATION",
                "DATAAREAID IN ({company})",
            ),
            "DIRPARTYTABLE": None,
        },
        ("CUSTTABLE.BANKACCOUNT", "VENDTABLE.BANKACCOUNT"),
        "dbo",
        ("DIRPARTYTABLE is the address book of the whole group: names of every company.",),
        {"company": "usmf"},
    ),
    "siesa": Erp(
        "Siesa Enterprise",
        "tsql",
        {
            name: f"f{name[1:4]}_id_cia IN ({{company}})"
            for name in [
                "t120_mc_items",
                "t121_mc_items_extensiones",
                "t150_mc_bodegas",
                "t200_mm_terceros",
                "t201_mm_clientes",
                "t202_mm_proveedores",
                "t253_co_auxiliares",
                "t284_co_ccosto",
                "t285_co_centro_op",
                "t350_co_docto_contable",
                "t351_co_mov_docto",
                "t353_co_saldo_abierto",
                "t400_cm_existencia",
                "t430_cm_pv_docto",
                "t431_cm_pv_movto",
                "t461_cm_docto_factura_venta",
                "t470_cm_movto_invent",
            ]
        },
        (),
        "dbo",
    ),
    "totvs-protheus": Erp(
        "TOTVS Protheus",
        "tsql",
        {
            **{
                f"{name}{{prefix}}0": f"{name[1:]}_FILIAL IN ({{company}})"
                for name in ["SB2", "SC5", "SC6", "SC7", "SD1", "SD2", "SE1", "SE2", "SF1", "SF2"]
            },
            "CT2{prefix}0": "CT2_FILIAL IN ({company})",
            **dict.fromkeys(
                (f"{name}{{prefix}}0" for name in ["SA1", "SA2", "SA3", "SB1", "SF4", "CT1"]), None
            ),
        },
        (),
        "dbo",
        (
            "{company} is the branch (filial). The group is part of the name: SA1010 is group 01.",
            "Customers, vendors and products are taken as shared (empty filial).",
            "Rows marked as deleted (D_E_L_E_T_) are never read.",
        ),
        {"company": "01"},
        "01",
        live="D_E_L_E_T_ = ' '",
    ),
    "erpnext": Erp(
        "ERPNext",
        "mariadb",
        {
            **{
                f"`tab{name}`": "company IN ({company})"
                for name in (
                    *_ERPNEXT,
                    "Payment Entry",
                    "GL Entry",
                    "Stock Ledger Entry",
                    "Account",
                    "Warehouse",
                )
            },
            **{
                f"`tab{child}`": f"parent IN (SELECT name FROM `tab{parent}`)"
                for parent, child in _ERPNEXT.items()
            },
            "`tabBin`": "warehouse IN (SELECT name FROM `tabWarehouse`)",
            **dict.fromkeys(
                (
                    f"`tab{name}`"
                    for name in (
                        "Customer",
                        "Supplier",
                        "Item",
                        "Item Group",
                        "Customer Group",
                        "Territory",
                    )
                ),
                None,
            ),
        },
        ("`tabPayment Entry`.bank_account_no",),
        None,
        (),
        {"company": "My Company"},
    ),
    "dolibarr": Erp(
        "Dolibarr",
        "mariadb",
        {
            **{
                f"{{prefix}}{name}": "entity IN ({company})"
                for name in [
                    "societe",
                    "socpeople",
                    "facture",
                    "commande",
                    "propal",
                    "facture_fourn",
                    "paiement",
                    "product",
                    "entrepot",
                ]
            },
            **{
                f"{{prefix}}{child}": f"{key} IN (SELECT rowid FROM {{prefix}}{parent})"
                for child, key, parent in (
                    ("facturedet", "fk_facture", "facture"),
                    ("commandedet", "fk_commande", "commande"),
                    ("facture_fourn_det", "fk_facture_fourn", "facture_fourn"),
                    ("product_stock", "fk_entrepot", "entrepot"),
                )
            },
        },
        (),
        None,
        ("On MySQL, change the dialect to mysql.",),
        prefix="llx_",
    ),
    "oracle-ebs": Erp(
        "Oracle E-Business Suite",
        "oracle",
        {
            **_each(
                "AP_INVOICES_ALL AP_INVOICE_LINES_ALL AP_INVOICE_DISTRIBUTIONS_ALL "
                "AP_SUPPLIER_SITES_ALL RA_CUSTOMER_TRX_ALL RA_CUSTOMER_TRX_LINES_ALL "
                "AR_PAYMENT_SCHEDULES_ALL OE_ORDER_HEADERS_ALL OE_ORDER_LINES_ALL "
                "PO_HEADERS_ALL PO_LINES_ALL",
                "ORG_ID IN ({company})",
            ),
            **_each("AP_SUPPLIERS HZ_PARTIES HZ_CUST_ACCOUNTS", None),
        },
        ("AP_SUPPLIERS.BANK_ACCOUNT_NUM", "AP_SUPPLIERS.NUM_1099", "AP_SUPPLIERS.INDIVIDUAL_1099"),
        "APPS",
        ("{company} is the operating unit (ORG_ID).",),
    ),
    "jd-edwards": Erp(
        "JD Edwards EnterpriseOne",
        "oracle",
        {
            **_by_letters("F4201:SH F4211:SD F4301:PH F4311:PD F0911:GL", "KCOO"),
            "F0911": "GLKCO IN ({company})",
            **_by_letters("F03B11:RP F0411:RP", "KCO"),
            **_each("F0101 F4101", None),
        },
        (),
        "PRODDTA",
        ("{company} is the document company, as text: 00001.",),
        {"company": "00001"},
    ),
    "peoplesoft": Erp(
        "PeopleSoft",
        "oracle",
        {
            **_each(
                "PS_LEDGER PS_JRNL_HEADER PS_JRNL_LN PS_VOUCHER PS_VOUCHER_LINE PS_BI_HDR "
                "PS_BI_LINE PS_ITEM PS_PO_HDR PS_PO_LINE PS_JOB",
                "BUSINESS_UNIT IN ({company})",
            ),
            **_each("PS_VENDOR PS_CUSTOMER PS_GL_ACCOUNT_TBL", None),
        },
        tuple(
            f"PS_JOB.{name}"
            for name in [
                "ANNUAL_RT",
                "MONTHLY_RT",
                "DAILY_RT",
                "HOURLY_RT",
                "COMPRATE",
                "CHANGE_AMT",
            ]
        ),
        "SYSADM",
        (
            "{company} is the business unit. If the units of HR differ from those of finance,",
            "give PS_JOB a value of its own, such as {hr_unit}.",
        ),
        {"company": "US001"},
    ),
}


def _words(text: str) -> tuple[str, ...]:
    return tuple(text.split())


_UNTRIED = "Not run on a real database yet: check it against yours first."


def _own_database(
    title: str, tables: str, hidden: str = "", *notes: str, schema: str | None = "dbo"
) -> Erp:
    """An ERP where each company has a database of its own, so no row needs a filter."""
    where = ("Each company has its own database: connect only to the one of yours.",)
    return Erp(
        title,
        "tsql",
        _each(tables, None),
        tuple(hidden.split()),
        schema,
        (*(notes or where), _UNTRIED),
        {},
        company_in_name=True,
    )


ERPS |= {
    "aspel-sae": Erp(
        "Aspel SAE on SQL Server",
        "tsql",
        dict.fromkeys(
            f"{name}{{prefix}}"
            for name in _words(
                "CLIE PROV INVE MULT ALMACENES VEND FACTF PAR_FACTF FACTV PAR_FACTV FACTP "
                "PAR_FACTP COMPC PAR_COMPC COMPO PAR_COMPO CUEN_M CUEN_DET PAGA_M MINVE"
            )
        ),
        tuple(
            name.replace(".", "{prefix}.")
            for name in _words(
                "PROV.CUENTA_BANCO PROV.CLABE PROV.TITULAR_CUENTA CLIE.NUMCTAPAGO FACTF.NUMCTAPAGO "
                "FACTV.NUMCTAPAGO FACTP.NUMCTAPAGO CUEN_DET.NUMCTAPAGO_ORIGEN "
                "CUEN_DET.NUMCTAPAGO_DESTINO CUEN_DET.NUMCHEQUE"
            )
        ),
        "dbo",
        ("The company is the number at the end of every table: CLIE01 is company 01.", _UNTRIED),
        {},
        "01",
        company_in_name=True,
    ),
    "contpaqi-comercial": _own_database(
        "CONTPAQi Comercial Premium",
        "admClientes admProductos admAlmacenes admExistenciaCosto admMaximosMinimos admDocumentos "
        "admMovimientos admConceptos admDocumentosModelo admAgentes admDomicilios "
        "admAsocCargosAbonos admAsientosContables admMovimientosContables admCuentasBancarias",
        "admCuentasBancarias.CNUMEROCUENTA admCuentasBancarias.CCLABE admCuentasBancarias.CCLAVE "
        "admConceptos.CGDAPASSW",
    ),
    "dynamics-gp": _own_database(
        "Dynamics GP",
        "RM00101 PM00200 IV00101 IV00102 IV40700 SOP10100 SOP10200 SOP30200 SOP30300 POP10100 "
        "POP10110 POP30300 POP30310 RM20101 RM30101 PM20000 PM30200 GL00100 GL00105 "
        "GL20000 GL30000",
        "RM00101.CRCRDNUM RM00101.CRCARDID RM00101.BANKNAME",
    ),
    "profit-plus": _own_database(
        "Profit Plus",
        "saCliente saProveedor saArticulo saStockAlmacen saAlmacen saFacturaVenta "
        "saFacturaVentaReng saPedidoVenta saPedidoVentaReng saFacturaCompra saFacturaCompraReng "
        "saOrdenCompra saOrdenCompraReng saDocumentoVenta saDocumentoCompra saCobro saPago "
        "saCuentaBancaria saMovimientoBanco saVendedor",
        "saCuentaBancaria.num_cta saCliente.password saCliente.login saVendedor.password",
    ),
    "sage-300": _own_database(
        "Sage 300",
        "ARCUS APVEN ICITEM ICILOC ICLOC ARIBH AROBL APOBL OEORDH OEORDD OEINVH OEINVD POPORH1 "
        "POPORL POINVH1 POINVL GLAMF GLAFS GLPOST BKACCT",
        "ARCUS.CCNUMBER ARCUS.CCEXP ARCUS.CCNAME BKACCT.BKACCT BKACCT.TRANSIT",
    ),
    "softland": _own_database(
        "Softland ERP (Exactus) on SQL Server",
        "CLIENTE PROVEEDOR ARTICULO BODEGA EXISTENCIA_BODEGA FACTURA FACTURA_LINEA PEDIDO "
        "PEDIDO_LINEA ORDEN_COMPRA ORDEN_COMPRA_LINEA EMBARQUE EMBARQUE_LINEA DOCUMENTOS_CC "
        "DOCUMENTOS_CP AUXILIAR_CC ASIENTO_DE_DIARIO DIARIO CUENTA_CONTABLE NIT",
        "CLIENTE.Tarjeta_Credito CLIENTE.Fecha_Vence_Tarj",
        "Each company has its own schema: set default_schema to the one of yours.",
        "Add the bank accounts of your suppliers to hidden_columns: we do not know their names.",
        schema=None,
    ),
    "tango-gestion": _own_database(
        "Tango Gestion",
        "GVA14 CPA01 STA11 STA19 STA22 STA14 STA20 GVA12 GVA53 GVA21 GVA03 CPA04 CPA46 CPA35 "
        "CPA36 GVA01 GVA10 GVA17 GVA23 ASIENTO_ANALITICO_CN",
        "",
        "Each company has its own database: connect only to the one of yours.",
        "Add bank accounts and other private columns to hidden_columns: none are listed here.",
    ),
    "epicor-kinetic": Erp(
        "Epicor Kinetic",
        "tsql",
        _each(
            "Customer Vendor Part PartWhse PartBin Warehse ShipTo OrderHed OrderDtl InvcHead "
            "InvcDtl APInvHed APInvDtl POHeader PODetail CashDtl GLJrnDtl GLPeriodBal",
            "Company IN ({company})",
        ),
        (),
        "Erp",
        ("{company} is the Company, as text.", _UNTRIED),
        {"company": "EPIC06"},
    ),
    "sankhya": Erp(
        "Sankhya",
        "oracle",
        {
            **_each("TGFCAB TGFITE TGFEST TGFFIN TCBLAN TSIEMP TSICTA", "CODEMP IN ({company})"),
            **_each("TGFPAR TGFPRO TGFLOC TGFVEN TGFTOP TGFGRU", None),
        },
        _words(
            "TGFPAR.CHAVEPIX TGFPAR.CODBCO TGFPAR.CODAGE TGFPAR.CODCTABCO TGFPAR.SENHAECONECT "
            "TSICTA.CODBCO TSICTA.CODAGE TSICTA.CODCTABCO TSICTA.CHAVEPIX TGFVEN.SENHA"
        ),
        None,
        ("{company} is the company (CODEMP). On SQL Server, change dialect to tsql.", _UNTRIED),
    ),
    "senior-erp": Erp(
        "Senior ERP (Sapiens)",
        "tsql",
        {
            **_each(
                "E070EMP E070FIL E085HCL E095HFO E140NFV E140IPV E140ISV E440NFC E440IPC E120PED "
                "E120IPD E205DEP E210MVP E210EST E075PRO E075DER E045PLA E301TCR E301MCR E501TCP "
                "E501MCP E640LCT",
                "CodEmp IN ({company})",
            ),
            **_each("E085CLI E095FOR", None),
        },
        _words(
            "E085CLI.SenCli E095FOR.SenFor E085HCL.CodBan E085HCL.CodAge E085HCL.CcbCli "
            "E095HFO.CodBan E095HFO.CodAge E095HFO.CcbFor"
        ),
        "dbo",
        ("{company} is the company (CodEmp). On Oracle, change dialect to oracle.", _UNTRIED),
    ),
}


@dataclass(frozen=True)
class Draft:
    """A starter policy, with what to tell the person who reviews it."""

    erp: Erp
    policy: dict[str, Any]
    shared: tuple[str, ...]  # readable tables without a filter
    missing: tuple[str, ...] = ()  # left out: the database lacks them, or what their filter needs

    def to_policy(self) -> Policy:
        return Policy.from_dict(self.policy)


def _parent(rule: str) -> str | None:
    found = re.search(r"\(SELECT .+? FROM (.+)\)$", rule)
    return found[1] if found else None


def _filterable(rule: str, columns: Collection[str]) -> bool:
    """Whether the table has the columns that its filter compares."""
    own = re.sub(r"\(SELECT .+", "", rule)
    used = re.findall(r'"?(\w+)"?\s+(?:=|IN\b|IS\b)', own)
    return {name.casefold() for name in used} <= {name.casefold() for name in columns}


def _key(name: str) -> str:
    return re.sub(r"[\[\]`\"]", "", name).casefold()


def known(name: str) -> Erp:
    """The ERP called ``name``."""
    if name not in ERPS:
        raise PolicyError(f"unknown ERP {name!r}: use one of {', '.join(sorted(ERPS))}")
    return ERPS[name]


def _prefix(erp: Erp, prefix: str | None) -> str:
    if prefix is not None and erp.prefix is None:
        raise PolicyError(f"{erp.title} has no prefix in the names of its tables")
    if prefix is not None and not re.fullmatch(r"[\w .,&()\-]+", prefix):
        raise PolicyError("the prefix can only have letters, digits, spaces and _ . , & ( ) -")
    return prefix if prefix is not None else erp.prefix or ""


def names(name: str, prefix: str | None = None) -> list[str]:
    """The tables of ERP ``name``, as the catalog of a database writes them."""
    erp = known(name)
    used = _prefix(erp, prefix)
    return [re.sub(r"[\[\]`\"]", "", table.replace("{prefix}", used)) for table in erp.tables]


def draft(
    name: str,
    *,
    prefix: str | None = None,
    single_company: bool = False,
    default_schema: str | None = None,
    found: Mapping[str, Collection[str]] | None = None,
) -> Draft:
    """The starter policy of ERP ``name``.

    ``prefix`` is what the tables start with (the company in Business Central, ``llx_`` in
    Dolibarr) or carry (the group in Protheus). ``single_company`` leaves the filters out.
    ``found`` are the tables and columns of a database: what it does not have is left out.
    """
    erp = known(name)
    used = _prefix(erp, prefix)

    def named(text: str) -> str:
        return text.replace("{prefix}", used)

    def filtered(rule: str | None) -> str | None:
        own = named(rule) if rule and not single_company else None
        return " AND ".join(part for part in (own, erp.live) if part) or None

    tables = {named(table): filtered(rule) for table, rule in erp.tables.items()}
    hidden = [named(column) for column in erp.hidden]
    missing: list[str] = []
    schema: dict[str, list[str]] = {}
    if found is not None:
        real = {_key(table).rsplit(".", 1)[-1] if "$" not in table else _key(table): columns
                for table, columns in found.items()}  # fmt: skip
        missing = [table for table in tables if _key(table) not in real]
        missing += [
            table
            for table, rule in tables.items()
            if rule and table not in missing and not _filterable(rule, real[_key(table)])
        ]
        while lost := [  # lines without their document: nothing says whose they are
            table
            for table, rule in tables.items()
            if rule and table not in missing and _parent(rule) in missing
        ]:
            missing += lost
        tables = {table: rule for table, rule in tables.items() if table not in missing}
        hidden = [
            column
            for column in hidden
            if any(_key(column).rsplit(".", 1)[-1] == c.casefold()
                   for c in real.get(_key(column).rsplit(".", 1)[0], ()))
        ]  # fmt: skip
        schema = {table: list(real[_key(table)]) for table in tables}
        if not tables:
            hint = "the prefix and the schema" if erp.prefix is not None else "the schema"
            raise PolicyError(
                f"the database has none of the tables of {erp.title} as expected: check {hint}"
            )
    filters = {table: rule for table, rule in tables.items() if rule}
    policy: dict[str, Any] = {"dialect": erp.dialect}
    schema_name = default_schema or erp.default_schema
    if schema_name:
        policy["default_schema"] = schema_name
    policy["tables"] = list(tables)
    if hidden:
        policy["hidden_columns"] = hidden
    if filters:
        policy["row_filters"] = filters
    policy["max_rows"] = MAX_ROWS
    if schema:
        policy["schema"] = schema
    shared = (
        ()
        if erp.company_in_name or single_company
        else tuple(t for t in tables if filters.get(t, erp.live) == erp.live)
    )
    result = Draft(erp, policy, shared, tuple(missing))
    _needs_parent(result)
    return result


def _needs_parent(result: Draft) -> None:
    """Load the policy: a filter that reads a table the database lacks fails here, not later."""
    from sqlguardllm.guard import Guard  # noqa: PLC0415 - guard imports policy

    Guard(result.to_policy())


def render(result: Draft, *, as_json: bool = False) -> str:
    """The policy file."""
    if as_json:
        return json.dumps(result.policy, indent=2, ensure_ascii=False) + "\n"
    try:
        import yaml  # noqa: PLC0415
    except ImportError as exc:
        raise PolicyError(
            'a YAML policy needs: pip install "sqlguardllm[yaml]" (or use --output policy.json)'
        ) from exc
    head = [f"Starter policy for {result.erp.title}, to review: every ERP is customized."]
    head += result.erp.notes
    body = yaml.safe_dump(result.policy, sort_keys=False, allow_unicode=True, width=100)
    return "".join(f"# {line}\n" for line in head) + str(body)


def review(result: Draft, path: Path) -> list[str]:
    """What the person should look at before using the policy."""
    policy = result.policy
    filters = policy.get("row_filters", {})
    lines = [
        f"{result.erp.title}: {len(policy['tables'])} tables, {len(filters)} with a row filter."
    ]
    lines += result.erp.notes
    if result.shared:
        lines.append(f"Every company sees these, they have no filter: {', '.join(result.shared)}")
    if not filters and not result.erp.company_in_name:
        lines.append("No row filters: whoever asks sees every row of these tables.")
    if result.missing:
        lines.append(f"Left out, not in the database as expected: {', '.join(result.missing)}")
    if str(path) != "-":
        context = (
            f" --context '{json.dumps(dict(result.erp.context))}'"
            if "{" in str([*filters.values()])
            else ""
        )
        sql = f"SELECT COUNT(*) AS n FROM {policy['tables'][0]}".replace("'", "'\\''")
        lines.append(
            f"Try it, with FILE being the new policy: "
            f"sqlguardllm check --policy FILE{context} '{sql}'"
        )
    return lines
