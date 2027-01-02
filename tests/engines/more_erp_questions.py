# ruff: noqa: E501
"""What people ask of Dynamics, Siesa, TOTVS Protheus, JD Edwards, PeopleSoft and Dolibarr, in SQL.

Like ``erp_questions``: a few public names of each ERP over invented rows, the company in the last
column of every filtered table, and ``~`` before a question that only has to run.
"""

from __future__ import annotations

import datetime as dt
import random

Rows = dict[str, list[tuple[object, ...]]]
Columns = dict[str, dict[str, str]]
_DAY = dt.timedelta(days=1)


def _day(rnd: random.Random) -> dt.date:
    return dt.date(2025, 1, 1) + rnd.randrange(540) * _DAY


def _money(rnd: random.Random) -> float:
    return rnd.randrange(-20_000, 900_000) / 100


# --- Dynamics 365 Business Central and NAV: the company is part of the name of the table ---------

_BC_APP = "437dbf0e-84ff-417a-965d-ed2bb9650972"


def _bc(table: str, company: str = "CRONUS International Ltd_") -> str:
    return f"[{company}${table}${_BC_APP}]"


_CUSTOMER, _ITEM, _HEADER, _LINE, _ENTRY, _DETAIL, _GL, _STOCK = (
    _bc(table)
    for table in (
        "Customer",
        "Item",
        "Sales Invoice Header",
        "Sales Invoice Line",
        "Cust_ Ledger Entry",
        "Detailed Cust_ Ledg_ Entry",
        "G_L Entry",
        "Item Ledger Entry",
    )
)
BUSINESS_CENTRAL_COLUMNS: Columns = {
    _CUSTOMER: {"[No_]": "text", "[Name]": "text", "[City]": "text"},
    _ITEM: {"[No_]": "text", "[Description]": "text", "[Unit Cost]": "num"},
    _HEADER: {"[No_]": "text", "[Sell-to Customer No_]": "text", "[Posting Date]": "ts"},
    _LINE: {
        "[Document No_]": "text",
        "[Line No_]": "int",
        "[No_]": "text",
        "[Quantity]": "num",
        "[Amount]": "num",
        "[Amount Including VAT]": "num",
    },
    _ENTRY: {
        "[Entry No_]": "int",
        "[Customer No_]": "text",
        "[Document No_]": "text",
        "[Due Date]": "ts",
        "[Open]": "TINYINT",
    },
    _DETAIL: {"[Cust_ Ledger Entry No_]": "int", "[Posting Date]": "ts", "[Amount (LCY)]": "num"},
    _GL: {"[G_L Account No_]": "text", "[Posting Date]": "ts", "[Amount]": "num"},
    _STOCK: {"[Item No_]": "text", "[Location Code]": "text", "[Quantity]": "num"},
}


def business_central_rows() -> Rows:
    rnd = random.Random(1)
    customers = [f"{n}0000" for n in range(1, 9)]
    items = [f"19{n:02d}-S" for n in range(8)]
    invoices = [f"1030{n:02d}" for n in range(40)]
    return {
        _CUSTOMER: [(c, f"Customer {c}", rnd.choice(["Medellin", "Cali"])) for c in customers],
        _ITEM: [(i, f"Item {i}", abs(_money(rnd))) for i in items],
        _HEADER: [(i, rnd.choice(customers[:6]), _day(rnd)) for i in invoices],
        _LINE: [
            (i, 10000 * n, rnd.choice(items), rnd.randrange(1, 9), _money(rnd), _money(rnd))
            for i in invoices
            for n in range(1, 4)
        ],
        _ENTRY: [
            (n, rnd.choice(customers), i, _day(rnd), n % 2) for n, i in enumerate(invoices, 1)
        ],
        _DETAIL: [(rnd.randrange(1, 41), _day(rnd), _money(rnd)) for _ in range(90)],
        _GL: [(rnd.choice(["4110", "4120", "6110"]), _day(rnd), _money(rnd)) for _ in range(90)],
        _STOCK: [
            (rnd.choice(items), rnd.choice(["BLUE", "RED", ""]), rnd.randrange(-9, 30))
            for _ in range(90)
        ],
    }


BUSINESS_CENTRAL: tuple[str, ...] = (
    f"SELECT TOP 5 WITH TIES c.[No_], c.[Name], SUM(l.[Amount Including VAT]) AS Total FROM {_CUSTOMER} c JOIN {_HEADER} h ON h.[Sell-to Customer No_] = c.[No_] JOIN {_LINE} l ON l.[Document No_] = h.[No_] GROUP BY c.[No_], c.[Name] ORDER BY Total DESC",
    f"SELECT FORMAT([Posting Date], 'yyyy-MM') AS [Month], SUM([Amount]) AS [Sales (LCY)] FROM [dbo].{_GL} WHERE [G_L Account No_] LIKE '41%' GROUP BY FORMAT([Posting Date], 'yyyy-MM')",
    f"SELECT e.[Customer No_], SUM(d.[Amount (LCY)]) AS [Remaining Amount] FROM {_ENTRY} e INNER JOIN {_DETAIL} d ON d.[Cust_ Ledger Entry No_] = e.[Entry No_] WHERE e.[Open] = 1 GROUP BY e.[Customer No_]",
    f"SELECT i.[No_], i.[Description], (SELECT ISNULL(SUM(s.[Quantity]), 0) FROM {_STOCK} s WITH (NOLOCK) WHERE s.[Item No_] = i.[No_]) AS Inventory FROM {_ITEM} i WITH (READUNCOMMITTED)",
    f"SELECT [Item No_], [BLUE], [RED] FROM (SELECT [Item No_], [Location Code], [Quantity] FROM {_STOCK}) s PIVOT (SUM([Quantity]) FOR [Location Code] IN ([BLUE], [RED])) p",
    f"SELECT c.[No_], c.[Name] FROM {_CUSTOMER} c WHERE NOT EXISTS (SELECT 1 FROM {_HEADER} h WHERE h.[Sell-to Customer No_] = c.[No_])",
    f"SELECT [Posting Date], SUM(SUM([Amount])) OVER (ORDER BY [Posting Date] ROWS UNBOUNDED PRECEDING) AS Running FROM {_GL} GROUP BY [Posting Date]",
    f"SELECT c.[No_], x.[No_] AS LastInvoice FROM {_CUSTOMER} c OUTER APPLY (SELECT TOP 1 h.[No_] FROM {_HEADER} h WHERE h.[Sell-to Customer No_] = c.[No_] ORDER BY h.[Posting Date] DESC, h.[No_]) x",
    f"~ SELECT [Customer No_], DATEDIFF(DAY, [Due Date], GETDATE()) AS Late FROM {_ENTRY} WHERE [Open] = 1 AND [Due Date] < CAST(GETDATE() AS DATE)",
)

# --- Dynamics 365 Finance & Operations and AX ----------------------------------------------------

DYNAMICS_COLUMNS: Columns = {
    "DIRPARTYTABLE": {"RECID": "BIGINT", "NAME": "text"},
    "INVENTDIM": {
        "INVENTDIMID": "text",
        "INVENTSITEID": "text",
        "INVENTLOCATIONID": "text",
        "DATAAREAID": "text",
    },
    "CUSTTABLE": {
        "ACCOUNTNUM": "text",
        "PARTY": "BIGINT",
        "CUSTGROUP": "text",
        "DATAAREAID": "text",
    },
    "CUSTINVOICEJOUR": {
        "INVOICEID": "text",
        "INVOICEACCOUNT": "text",
        "INVOICEDATE": "ts",
        "INVOICEAMOUNTMST": "num",
        "PARTITION": "BIGINT",
        "DATAAREAID": "text",
    },
    "CUSTTRANS": {
        "ACCOUNTNUM": "text",
        "DUEDATE": "ts",
        "AMOUNTCUR": "num",
        "SETTLEAMOUNTCUR": "num",
        "CLOSED": "ts",
        "DATAAREAID": "text",
    },
    "INVENTSUM": {
        "ITEMID": "text",
        "INVENTDIMID": "text",
        "PHYSICALINVENT": "num",
        "CLOSED": "int",
        "DATAAREAID": "text",
    },
}


def dynamics_rows() -> Rows:
    rnd = random.Random(2)
    rows: Rows = {name: [] for name in DYNAMICS_COLUMNS}
    rows["DIRPARTYTABLE"] = [(5637144576 + n, f"Party {n}") for n in range(8)]
    for area in ("usmf", "demf"):
        rows["INVENTDIM"] += [(f"#{n}", str(n % 2 + 1), f"{n}1", area) for n in range(4)]
        rows["CUSTTABLE"] += [
            (f"US-{n:03d}", 5637144576 + n, str(10 + n % 3), area) for n in range(8)
        ]
        rows["CUSTINVOICEJOUR"] += [
            (f"CIV-{n:05d}", f"US-{rnd.randrange(6):03d}", _day(rnd), _money(rnd), 5637144576, area)
            for n in range(40)
        ]
        rows["CUSTTRANS"] += [
            (
                f"US-{rnd.randrange(8):03d}",
                _day(rnd),
                _money(rnd),
                0,
                rnd.choice([dt.date(1900, 1, 1), _day(rnd)]),
                area,
            )
            for _ in range(40)
        ]
        rows["INVENTSUM"] += [
            (f"D{rnd.randrange(5):04d}", f"#{rnd.randrange(4)}", rnd.randrange(-5, 50), n % 2, area)
            for n in range(40)
        ]
    return rows


DYNAMICS: tuple[str, ...] = (
    "SELECT TOP 20 PERCENT ct.ACCOUNTNUM, dp.NAME, SUM(j.INVOICEAMOUNTMST) AS T FROM CUSTTABLE ct JOIN DIRPARTYTABLE dp ON dp.RECID = ct.PARTY JOIN CUSTINVOICEJOUR j ON j.INVOICEACCOUNT = ct.ACCOUNTNUM AND j.DATAAREAID = ct.DATAAREAID GROUP BY ct.ACCOUNTNUM, dp.NAME ORDER BY T DESC",
    "SELECT s.ITEMID, d.INVENTSITEID, d.INVENTLOCATIONID, SUM(s.PHYSICALINVENT) AS Q FROM dbo.INVENTSUM s INNER JOIN dbo.INVENTDIM d ON s.INVENTDIMID = d.INVENTDIMID AND s.DATAAREAID = d.DATAAREAID WHERE s.CLOSED = 0 GROUP BY GROUPING SETS ((s.ITEMID), (d.INVENTSITEID, d.INVENTLOCATIONID), ())",
    "SELECT ACCOUNTNUM, EOMONTH(DUEDATE) AS M, SUM(AMOUNTCUR - SETTLEAMOUNTCUR) AS S FROM CUSTTRANS WHERE CLOSED = '1900-01-01' GROUP BY ACCOUNTNUM, EOMONTH(DUEDATE)",
    "SELECT INVOICEID, INVOICEDATE FROM CUSTINVOICEJOUR ORDER BY INVOICEDATE DESC, INVOICEID OFFSET 10 ROWS FETCH NEXT 10 ROWS ONLY",
    "SELECT PARTITION, DATAAREAID, COUNT(*) AS N FROM CUSTINVOICEJOUR GROUP BY PARTITION, DATAAREAID",
    "SELECT DATAAREAID, COUNT(DISTINCT INVOICEACCOUNT) AS N FROM CUSTINVOICEJOUR WHERE DATAAREAID = 'usmf' GROUP BY DATAAREAID",
    "WITH m AS (SELECT DATEFROMPARTS(YEAR(INVOICEDATE), MONTH(INVOICEDATE), 1) AS M, SUM(INVOICEAMOUNTMST) AS V FROM CUSTINVOICEJOUR GROUP BY DATEFROMPARTS(YEAR(INVOICEDATE), MONTH(INVOICEDATE), 1)) SELECT M, V, V - LAG(V) OVER (ORDER BY M) AS Change FROM m",
    "SELECT ct.CUSTGROUP, STRING_AGG(ct.ACCOUNTNUM, ', ') WITHIN GROUP (ORDER BY ct.ACCOUNTNUM) AS Accounts FROM CUSTTABLE ct GROUP BY ct.CUSTGROUP",
    "~ SELECT ACCOUNTNUM, SUM(CASE WHEN DUEDATE < GETUTCDATE() THEN AMOUNTCUR ELSE 0 END) AS Late FROM CUSTTRANS GROUP BY ACCOUNTNUM OPTION (RECOMPILE)",
)

# --- Siesa Enterprise ----------------------------------------------------------------------------

SIESA_COLUMNS: Columns = {
    "t200_mm_terceros": {
        "f200_rowid": "int",
        "f200_nit": "text",
        "f200_razon_social": "text",
        "f200_id_cia": "int",
    },
    "t350_co_docto_contable": {
        "f350_rowid": "int",
        "f350_id_co": "text",
        "f350_id_tipo_docto": "text",
        "f350_consec_docto": "int",
        "f350_fecha": "ts",
        "f350_id_periodo": "int",
        "f350_ind_estado": "int",
        "f350_id_cia": "int",
    },
    "t353_co_saldo_abierto": {
        "f353_rowid_tercero": "int",
        "f353_fecha_vcto": "ts",
        "f353_total_db": "num",
        "f353_total_cr": "num",
        "f353_id_cia": "int",
    },
    "t461_cm_docto_factura_venta": {
        "f461_rowid_docto": "int",
        "f461_rowid_tercero_fact": "int",
        "f461_id_cia": "int",
    },
    "t470_cm_movto_invent": {
        "f470_rowid_docto_fact": "int",
        "f470_rowid_item_ext": "int",
        "f470_cant_1": "num",
        "f470_vlr_neto": "num",
        "f470_id_cia": "int",
    },
}


def siesa_rows() -> Rows:
    rnd = random.Random(3)
    rows: Rows = {name: [] for name in SIESA_COLUMNS}
    for company in (1, 2):
        base = company * 1000
        rows["t200_mm_terceros"] += [
            (base + n, f"90012345{n}", f"Tercero {n} S.A.S.", company) for n in range(8)
        ]
        for n in range(40):
            day = _day(rnd)
            rows["t350_co_docto_contable"].append(
                (
                    base + n,
                    rnd.choice(["001", "002"]),
                    rnd.choice(["FEV", "NCV"]),
                    n + 1,
                    day,
                    day.year * 100 + day.month,
                    n % 3,
                    company,
                )
            )
            rows["t461_cm_docto_factura_venta"].append((base + n, base + rnd.randrange(6), company))
            rows["t353_co_saldo_abierto"].append(
                (base + rnd.randrange(8), _day(rnd), abs(_money(rnd)), abs(_money(rnd)), company)
            )
            rows["t470_cm_movto_invent"] += [
                (base + n, rnd.randrange(6), rnd.randrange(1, 9), _money(rnd), company)
                for _ in range(2)
            ]
    return rows


SIESA: tuple[str, ...] = (
    "SELECT TOP 10 f200_razon_social, SUM(f470_vlr_neto) AS ventas FROM t470_cm_movto_invent INNER JOIN t461_cm_docto_factura_venta ON f461_rowid_docto = f470_rowid_docto_fact INNER JOIN t200_mm_terceros ON f200_rowid = f461_rowid_tercero_fact GROUP BY f200_razon_social ORDER BY ventas DESC",
    "SELECT t350.f350_id_co, SUM(t470.f470_vlr_neto) AS neto FROM dbo.t350_co_docto_contable AS t350 INNER JOIN dbo.t461_cm_docto_factura_venta AS t461 ON t461.f461_rowid_docto = t350.f350_rowid AND t461.f461_id_cia = t350.f350_id_cia INNER JOIN dbo.t470_cm_movto_invent AS t470 ON t470.f470_rowid_docto_fact = t461.f461_rowid_docto AND t470.f470_id_cia = t461.f461_id_cia WHERE t350.f350_ind_estado = 1 GROUP BY t350.f350_id_co",
    "SELECT f350_id_co, f350_id_tipo_docto + '-' + RIGHT('00000000' + CAST(f350_consec_docto AS VARCHAR(8)), 8) AS docto, CONVERT(VARCHAR(10), f350_fecha, 103) AS fecha FROM t350_co_docto_contable WHERE f350_id_periodo BETWEEN 202501 AND 202512",
    "SELECT t200.f200_nit, cartera.saldo FROM t200_mm_terceros t200 LEFT JOIN (SELECT f353_rowid_tercero, SUM(f353_total_db - f353_total_cr) AS saldo FROM t353_co_saldo_abierto GROUP BY f353_rowid_tercero) cartera ON cartera.f353_rowid_tercero = t200.f200_rowid",
    "SELECT t200.f200_razon_social, ult.f350_fecha FROM t200_mm_terceros t200 OUTER APPLY (SELECT TOP 1 t350.f350_fecha FROM t461_cm_docto_factura_venta f JOIN t350_co_docto_contable t350 ON t350.f350_rowid = f.f461_rowid_docto WHERE f.f461_rowid_tercero_fact = t200.f200_rowid ORDER BY t350.f350_fecha DESC) ult",
    "SELECT f350_id_tipo_docto, [001], [002] FROM (SELECT f350_id_tipo_docto, f350_id_co, f350_rowid FROM t350_co_docto_contable) d PIVOT (COUNT(f350_rowid) FOR f350_id_co IN ([001], [002])) p",
    "SELECT f350_id_periodo, COUNT(*) AS doctos, SUM(COUNT(*)) OVER (ORDER BY f350_id_periodo) AS acumulado FROM t350_co_docto_contable GROUP BY f350_id_periodo",
    "SELECT f200_razon_social FROM t200_mm_terceros WHERE f200_id_cia = 1 AND f200_razon_social COLLATE Latin1_General_CI_AI LIKE '%tercero%' AND f200_rowid NOT IN (SELECT f461_rowid_tercero_fact FROM t461_cm_docto_factura_venta)",
    "~ SELECT f200_nit, CASE WHEN DATEDIFF(DAY, f353_fecha_vcto, GETDATE()) <= 30 THEN '0-30' ELSE '31+' END AS rango, SUM(f353_total_db - f353_total_cr) AS saldo FROM t353_co_saldo_abierto JOIN t200_mm_terceros ON f200_rowid = f353_rowid_tercero GROUP BY f200_nit, CASE WHEN DATEDIFF(DAY, f353_fecha_vcto, GETDATE()) <= 30 THEN '0-30' ELSE '31+' END",
)

# --- TOTVS Protheus: dates are text, and deleted rows are marked ---------------------------------

PROTHEUS_COLUMNS: Columns = {
    "SA1010": {"A1_COD": "text", "A1_NOME": "text", "D_E_L_E_T_": "text"},
    "SD2010": {
        "D2_DOC": "text",
        "D2_CLIENTE": "text",
        "D2_COD": "text",
        "D2_EMISSAO": "text",
        "D2_TOTAL": "num",
        "D_E_L_E_T_": "text",
        "D2_FILIAL": "text",
    },
    "SE1010": {
        "E1_CLIENTE": "text",
        "E1_VENCREA": "text",
        "E1_SALDO": "num",
        "D_E_L_E_T_": "text",
        "E1_FILIAL": "text",
    },
}


def protheus_rows() -> Rows:
    rnd = random.Random(4)
    rows: Rows = {name: [] for name in PROTHEUS_COLUMNS}
    rows["SA1010"] = [(f"{n:06d}", f"Cliente {n}", "*" if n == 7 else " ") for n in range(8)]
    for branch in ("01", "02"):
        for n in range(60):
            rows["SD2010"].append(
                (
                    f"{n // 2:09d}",
                    f"{rnd.randrange(8):06d}",
                    f"P{rnd.randrange(5)}",
                    f"{_day(rnd):%Y%m%d}",
                    _money(rnd),
                    rnd.choice([" ", " ", "*"]),
                    branch,
                )
            )
            rows["SE1010"].append(
                (f"{rnd.randrange(8):06d}", f"{_day(rnd):%Y%m%d}", _money(rnd), " ", branch)
            )
    return rows


PROTHEUS: tuple[str, ...] = (
    "SELECT A1_COD, A1_NOME, SUM(D2_TOTAL) AS TOTAL FROM SD2010 SD2 INNER JOIN SA1010 SA1 ON SA1.A1_COD = SD2.D2_CLIENTE AND SA1.D_E_L_E_T_ = ' ' WHERE SD2.D_E_L_E_T_ = ' ' AND D2_EMISSAO BETWEEN '20250101' AND '20251231' GROUP BY A1_COD, A1_NOME",
    "SELECT SUBSTRING(D2_EMISSAO, 1, 6) AS MES, SUM(D2_TOTAL) AS TOTAL FROM SD2010 (NOLOCK) WHERE D_E_L_E_T_ <> '*' GROUP BY SUBSTRING(D2_EMISSAO, 1, 6)",
    "SELECT DISTINCT D2_DOC, CONVERT(VARCHAR(10), CONVERT(DATE, D2_EMISSAO, 112), 103) AS EMISSAO FROM SD2010 WITH (NOLOCK) WHERE D_E_L_E_T_ = ''",
    "SELECT E1_CLIENTE, SUM(E1_SALDO) AS SALDO FROM dbo.SE1010 SE1 WHERE SE1.D_E_L_E_T_ = ' ' AND E1_FILIAL = '01' AND E1_SALDO > 0 GROUP BY E1_CLIENTE HAVING SUM(E1_SALDO) > 1000",
    "SELECT * FROM (SELECT D2_COD, D2_TOTAL, ROW_NUMBER() OVER (PARTITION BY D2_COD ORDER BY D2_TOTAL DESC, D2_DOC) AS ORDEM FROM SD2010 WHERE D_E_L_E_T_ = ' ') T WHERE ORDEM <= 3",
    "~ SELECT E1_CLIENTE, E1_VENCREA FROM SE1010 WHERE E1_VENCREA < CONVERT(VARCHAR(8), GETDATE(), 112)",
)

# --- Dolibarr ------------------------------------------------------------------------------------

DOLIBARR_COLUMNS: Columns = {
    "llx_societe": {"rowid": "int", "nom": "text", "entity": "int"},
    "llx_facture": {
        "rowid": "int",
        "ref": "text",
        "fk_soc": "int",
        "datef": "date",
        "fk_statut": "int",
        "total_ht": "num",
        "total_ttc": "num",
        "entity": "int",
    },
}


def dolibarr_rows() -> Rows:
    rnd = random.Random(5)
    rows: Rows = {name: [] for name in DOLIBARR_COLUMNS}
    for entity in (1, 2):
        base = entity * 100
        rows["llx_societe"] += [(base + n, f"Societe {n}", entity) for n in range(8)]
        rows["llx_facture"] += [
            (
                base + n,
                f"FA2501-{n:04d}",
                base + rnd.randrange(6),
                _day(rnd),
                n % 4,
                _money(rnd),
                _money(rnd),
                entity,
            )
            for n in range(40)
        ]
    return rows


DOLIBARR: tuple[str, ...] = (
    "SELECT s.nom, SUM(f.total_ht) AS total FROM llx_facture f JOIN llx_societe s ON s.rowid = f.fk_soc WHERE f.fk_statut IN (1, 2) GROUP BY s.nom WITH ROLLUP",
    "SELECT DATE_FORMAT(datef, '%Y-%m') AS m, SUM(total_ttc) AS t FROM llx_facture GROUP BY m HAVING t <> 0",
    "SELECT fk_soc, GROUP_CONCAT(DISTINCT ref ORDER BY ref DESC SEPARATOR ', ') AS refs FROM llx_facture GROUP BY fk_soc",
    "SELECT s.nom, IFNULL((SELECT MAX(f.datef) FROM llx_facture AS f WHERE f.fk_soc = s.rowid), '-') AS last_invoice FROM llx_societe AS s",
    "SELECT `ref`, IF(fk_statut = 2, 'paid', 'open') AS state FROM `llx_facture` WHERE entity IN (1) ORDER BY datef, rowid LIMIT 5, 10",
    "~ SELECT ref FROM llx_facture WHERE datef >= DATE_SUB(CURDATE(), INTERVAL 1 YEAR)",
)

# --- JD Edwards: dates are CYYDDD, amounts are in cents -------------------------------------------

JDE_COLUMNS: Columns = {
    "F0101": {"ABAN8": "int", "ABALPH": "text"},
    "F4211": {"SDDOCO": "int", "SDAN8": "int", "SDTRDJ": "int", "SDAEXP": "int", "SDKCOO": "text"},
    "F0911": {"GLAID": "text", "GLDGJ": "int", "GLAA": "int", "GLLT": "text", "GLKCO": "text"},
}


def _julian(day: dt.date) -> int:
    return (day.year - 1900) * 1000 + day.timetuple().tm_yday


def jde_rows() -> Rows:
    rnd = random.Random(6)
    rows: Rows = {name: [] for name in JDE_COLUMNS}
    rows["F0101"] = [(4240 + n, f"Address {n}") for n in range(8)]
    for company in ("00001", "00200"):
        for n in range(50):
            rows["F4211"].append(
                (n // 2, 4240 + rnd.randrange(6), _julian(_day(rnd)), rnd.randrange(99999), company)
            )
            rows["F0911"].append(
                (f"{rnd.randrange(4):08d}", _julian(_day(rnd)), rnd.randrange(-9999, 9999),
                 rnd.choice(["AA", "BA"]), company)
            )  # fmt: skip
    return rows


JDE: tuple[str, ...] = (
    "SELECT ABAN8, ABALPH, SUM(SDAEXP) / 100 AS SALES FROM F4211 JOIN F0101 ON ABAN8 = SDAN8 WHERE SDTRDJ BETWEEN 125001 AND 125365 GROUP BY ABAN8, ABALPH",
    "SELECT TO_DATE(TO_CHAR(GLDGJ + 1900000), 'YYYYDDD') AS D, SUM(GLAA) / 100 AS A FROM F0911 WHERE GLLT = 'AA' GROUP BY TO_DATE(TO_CHAR(GLDGJ + 1900000), 'YYYYDDD')",
    "SELECT A.ABAN8, NVL(S.V, 0) AS V FROM F0101 A, (SELECT SDAN8, SUM(SDAEXP) AS V FROM F4211 GROUP BY SDAN8) S WHERE A.ABAN8 = S.SDAN8(+)",
    "SELECT SDAN8, LISTAGG(SDDOCO, ',') WITHIN GROUP (ORDER BY SDDOCO) AS ORDERS FROM erp_all.F4211 GROUP BY SDAN8",
    "SELECT ABAN8 FROM F0101 MINUS SELECT SDAN8 FROM F4211",
    "SELECT GLAID, DECODE(GLLT, 'AA', 'Actual', 'Budget') AS LEDGER, SUM(GLAA) AS A FROM F0911 GROUP BY ROLLUP(GLAID, DECODE(GLLT, 'AA', 'Actual', 'Budget'))",
)

# --- PeopleSoft: effective dates ------------------------------------------------------------------

PEOPLESOFT_COLUMNS: Columns = {
    "PS_JOB": {
        "EMPLID": "text",
        "EFFDT": "date",
        "EFFSEQ": "int",
        "DEPTID": "text",
        "COMPANY": "text",
        "BUSINESS_UNIT": "text",
    },
    "PS_LEDGER": {
        "ACCOUNT": "text",
        "LEDGER": "text",
        "FISCAL_YEAR": "int",
        "ACCOUNTING_PERIOD": "int",
        "POSTED_TOTAL_AMT": "num",
        "BUSINESS_UNIT": "text",
    },
}


def peoplesoft_rows() -> Rows:
    rnd = random.Random(7)
    rows: Rows = {name: [] for name in PEOPLESOFT_COLUMNS}
    for number, company in enumerate(("US001", "FRA01")):
        rows["PS_JOB"] += [
            (
                f"K{number}{n % 9:03d}",
                _day(rnd),
                n % 2,
                rnd.choice(["10100", "10200"]),
                company,
                company,
            )
            for n in range(40)
        ]
        rows["PS_LEDGER"] += [
            (rnd.choice(["100000", "400000"]), rnd.choice(["ACTUALS", "BUDGET"]),
             rnd.choice([2025, 2026]), rnd.randrange(1, 13), _money(rnd), company)
            for _ in range(60)
        ]  # fmt: skip
    return rows


PEOPLESOFT: tuple[str, ...] = (
    "SELECT A.EMPLID, A.DEPTID FROM PS_JOB A WHERE A.EFFDT = (SELECT MAX(B.EFFDT) FROM PS_JOB B WHERE B.EMPLID = A.EMPLID AND B.EFFDT <= DATE '2026-12-31') AND A.EFFSEQ = (SELECT MAX(C.EFFSEQ) FROM PS_JOB C WHERE C.EMPLID = A.EMPLID AND C.EFFDT = A.EFFDT)",
    "SELECT ACCOUNT, SUM(POSTED_TOTAL_AMT) AS T FROM PS_LEDGER WHERE LEDGER = 'ACTUALS' AND FISCAL_YEAR = 2026 AND ACCOUNTING_PERIOD BETWEEN 1 AND 12 GROUP BY ROLLUP(ACCOUNT)",
    "SELECT * FROM (SELECT ACCOUNT, LEDGER, POSTED_TOTAL_AMT FROM PS_LEDGER) PIVOT (SUM(POSTED_TOTAL_AMT) FOR LEDGER IN ('ACTUALS' AS ACTUALS, 'BUDGET' AS BUDGET))",
    "SELECT DEPTID, COUNT(DISTINCT EMPLID) AS PEOPLE FROM PS_JOB WHERE COMPANY = 'US001' GROUP BY DEPTID",
    "~ SELECT EMPLID, TRUNC(MONTHS_BETWEEN(SYSDATE, EFFDT)) AS MONTHS FROM PS_JOB WHERE EFFDT <= SYSDATE",
)
