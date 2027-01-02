"""SAP Business One style questions for SAP HANA, with a small invented company.

The tables carry a few of the public column names of SAP Business One. All the rows are made up.
"""

# ruff: noqa: E501

from __future__ import annotations

import datetime as dt
import random

BRANCH = 1
BY_BRANCH = ("OINV", "INV1", "ORCT", "JDT1")
# Stock is of the branch of its warehouse: OWHS says which one that is, in ``BPLid``.
OWN_WAREHOUSES = ("01", "02")

COLUMNS: dict[str, dict[str, str]] = {
    "OINV": {
        "DocEntry": "INTEGER", "DocNum": "INTEGER", "CardCode": "NVARCHAR(15)",
        "CardName": "NVARCHAR(100)", "DocDate": "TIMESTAMP", "DocDueDate": "TIMESTAMP",
        "DocTotal": "DECIMAL(21,6)", "PaidToDate": "DECIMAL(21,6)", "VatSum": "DECIMAL(21,6)",
        "DocCur": "NVARCHAR(3)", "CANCELED": "NVARCHAR(1)", "DocStatus": "NVARCHAR(1)",
        "SlpCode": "INTEGER", "Comments": "NVARCHAR(254)", "BPLId": "INTEGER",
    },
    "INV1": {
        "DocEntry": "INTEGER", "LineNum": "INTEGER", "ItemCode": "NVARCHAR(50)",
        "Dscription": "NVARCHAR(200)", "Quantity": "DECIMAL(21,6)", "Price": "DECIMAL(21,6)",
        "LineTotal": "DECIMAL(21,6)", "WhsCode": "NVARCHAR(8)", "BPLId": "INTEGER",
    },
    "OCRD": {
        "CardCode": "NVARCHAR(15)", "CardName": "NVARCHAR(100)", "CardType": "NVARCHAR(1)",
        "GroupCode": "SMALLINT", "Balance": "DECIMAL(21,6)", "City": "NVARCHAR(100)",
        "E_Mail": "NVARCHAR(100)", "CreateDate": "TIMESTAMP",
    },
    "OITM": {
        "ItemCode": "NVARCHAR(50)", "ItemName": "NVARCHAR(200)", "ItmsGrpCod": "SMALLINT",
        "OnHand": "DECIMAL(21,6)", "AvgPrice": "DECIMAL(21,6)", "validFor": "NVARCHAR(1)",
    },
    "OITW": {
        "ItemCode": "NVARCHAR(50)", "WhsCode": "NVARCHAR(8)", "OnHand": "DECIMAL(21,6)",
        "IsCommited": "DECIMAL(21,6)", "OnOrder": "DECIMAL(21,6)", "MinStock": "DECIMAL(21,6)",
    },
    "OWHS": {"WhsCode": "NVARCHAR(8)", "WhsName": "NVARCHAR(100)", "BPLid": "INTEGER"},
    "OITB": {"ItmsGrpCod": "SMALLINT", "ItmsGrpNam": "NVARCHAR(100)"},
    "OSLP": {"SlpCode": "INTEGER", "SlpName": "NVARCHAR(155)"},
    "ORCT": {
        "DocEntry": "INTEGER", "CardCode": "NVARCHAR(15)", "DocDate": "TIMESTAMP",
        "DocTotal": "DECIMAL(21,6)", "BPLId": "INTEGER",
    },
    "JDT1": {
        "TransId": "INTEGER", "Line_ID": "INTEGER", "Account": "NVARCHAR(15)",
        "Debit": "DECIMAL(21,6)", "Credit": "DECIMAL(21,6)", "RefDate": "TIMESTAMP",
        "ShortName": "NVARCHAR(15)", "BPLId": "INTEGER",
    },
    "OACT": {
        "AcctCode": "NVARCHAR(15)", "AcctName": "NVARCHAR(100)", "FatherNum": "NVARCHAR(15)",
        "Levels": "SMALLINT",
    },
}  # fmt: skip


def rows() -> dict[str, list[tuple[object, ...]]]:
    """The same invented company every time."""
    pick = random.Random(20270102)
    start = dt.datetime(2025, 1, 1)
    customers = [(f"C{n:05d}", f"Cliente {n}") for n in range(1, 21)]
    data: dict[str, list[tuple[object, ...]]] = {name: [] for name in COLUMNS}
    cities = ["Medellín", "Bogotá", "Cali", None]
    for n, (code, name) in enumerate(customers):
        created = start + dt.timedelta(days=9 * n)
        kind = "S" if n % 7 == 6 else "C"
        mail = None if n % 5 == 0 else f"compras{n}@example.com"
        balance = pick.randint(0, 900) * 10
        data["OCRD"].append((code, name, kind, 100 + n % 3, balance, cities[n % 4], mail, created))
    data["OITB"] = [(100, "Herramientas"), (101, "Repuestos"), (102, "Servicios")]
    data["OSLP"] = [(-1, "-Ningún empleado-"), (1, "Ana Ruiz"), (2, "Luis Mora"), (3, "Eva Gil")]
    for n in range(1, 16):
        code = f"A{n:04d}"
        active = "N" if n % 6 == 0 else "Y"
        stock = pick.randint(0, 300)
        data["OITM"].append((code, f"Artículo {n}", 100 + n % 3, stock, 5 * n, active))
        for warehouse in ("01", "02"):
            data["OITW"].append((code, warehouse, pick.randint(0, 150), n % 4, n % 9, 20))
    data["OWHS"] = [(code, f"Bodega {code}", BRANCH) for code in OWN_WAREHOUSES]
    data["OWHS"].append(("03", "Bodega 03", BRANCH + 1))
    data["OITW"] += [(f"A{n:04d}", "03", 7 * n, n % 4, n % 9, 20) for n in range(1, 16)]
    data["OACT"] = [
        ("1", "Activo", None, 1), ("11", "Caja y bancos", "1", 2), ("1105", "Caja", "11", 3),
        ("4", "Ingresos", None, 1), ("41", "Ventas", "4", 2), ("4135", "Comercio", "41", 3),
    ]  # fmt: skip
    for n in range(1, 161):
        code, name = customers[pick.randrange(len(customers))]
        day = start + dt.timedelta(days=pick.randrange(730))
        branch = 1 + n % 3
        total = 0
        for line in range(1 + n % 3):
            item, quantity = pick.randint(1, 15), pick.randint(1, 20)
            amount = quantity * 7 * item
            total += amount
            text = f"Artículo {item}"
            warehouse = f"0{1 + line % 2}"
            data["INV1"].append(
                (n, line, f"A{item:04d}", text, quantity, 7 * item, amount, warehouse, branch)
            )
        paid = total if n % 4 == 0 else total // 2 if n % 4 == 1 else 0
        status = "C" if paid == total else "O"
        canceled = "Y" if n % 20 == 0 else "N"
        note = None if n % 3 else f"Pedido {n}"
        data["OINV"].append(
            (n, 1000 + n, code, name, day, day + dt.timedelta(days=30), total, paid,
             total * 19 // 100, "USD" if n % 10 == 0 else "COP", canceled, status,
             n % 4 or -1, note, branch)
        )  # fmt: skip
        if paid:
            data["ORCT"].append((n, code, day + dt.timedelta(days=12), paid, branch))
        data["JDT1"].append((n, 0, "1105", total, 0, day, code, branch))
        data["JDT1"].append((n, 1, "4135", 0, total, day, "4135", branch))
    return data


# What people ask of an ERP, in the SQL that is written for HANA.
QUESTIONS: tuple[str, ...] = (
    # Sales
    'SELECT COUNT(*) FROM OINV',
    'SELECT COUNT(*) AS "Facturas", SUM("DocTotal") AS "Ventas" FROM "OINV" WHERE "CANCELED" = \'N\'',
    'SELECT SUM(T0."DocTotal" - T0."VatSum") AS "Neto" FROM OINV T0 WHERE YEAR(T0."DocDate") = 2026',
    'SELECT T0."CardCode", T0."CardName", SUM(T0."DocTotal") AS "Total" FROM OINV T0 WHERE T0."CANCELED" = \'N\' GROUP BY T0."CardCode", T0."CardName" ORDER BY SUM(T0."DocTotal") DESC, T0."CardCode" LIMIT 10',
    'SELECT TOP 5 T0."CardName", SUM(T0."DocTotal") "Total" FROM OINV T0 GROUP BY T0."CardName" ORDER BY "Total" DESC, 1',
    'SELECT YEAR("DocDate") AS "Año", MONTH("DocDate") AS "Mes", SUM("DocTotal") AS "Ventas" FROM OINV GROUP BY YEAR("DocDate"), MONTH("DocDate") ORDER BY 1, 2',
    'SELECT TO_VARCHAR("DocDate", \'YYYY-MM\') AS "Mes", SUM("DocTotal") AS "Ventas" FROM OINV GROUP BY TO_VARCHAR("DocDate", \'YYYY-MM\') ORDER BY "Mes"',
    'SELECT EXTRACT(YEAR FROM "DocDate") AS Y, COUNT(*) AS N FROM OINV GROUP BY EXTRACT(YEAR FROM "DocDate") ORDER BY Y',
    'SELECT T0."DocNum", T0."DocDate", T0."DocTotal" FROM OINV T0 WHERE T0."DocDate" BETWEEN \'2026-01-01\' AND \'2026-03-31\' ORDER BY T0."DocNum"',
    'SELECT T0."DocNum" FROM OINV T0 WHERE T0."DocDate" >= TO_DATE(\'2026-01-01\', \'YYYY-MM-DD\') AND T0."DocDate" < ADD_MONTHS(TO_DATE(\'2026-01-01\'), 3) ORDER BY T0."DocNum"',
    'SELECT T0."DocNum" FROM OINV T0 WHERE T0."DocDate" >= DATE\'2026-06-01\' ORDER BY T0."DocNum"',
    'SELECT T0."DocNum" FROM OINV T0 WHERE T0."DocDate" >= TIMESTAMP\'2026-06-01 00:00:00\' ORDER BY T0."DocNum"',
    'SELECT T1."SlpName", COUNT(*) AS "Facturas", SUM(T0."DocTotal") AS "Ventas" FROM OINV T0 INNER JOIN OSLP T1 ON T0."SlpCode" = T1."SlpCode" GROUP BY T1."SlpName" ORDER BY "Ventas" DESC',
    'SELECT T1."SlpName", ROUND(AVG(T0."DocTotal"), 2) AS "Ticket" FROM OSLP T1 LEFT OUTER JOIN OINV T0 ON T0."SlpCode" = T1."SlpCode" GROUP BY T1."SlpName" ORDER BY T1."SlpName"',
    'SELECT DISTINCT "DocCur" FROM OINV ORDER BY "DocCur"',
    'SELECT TOP 3 DISTINCT "CardCode" FROM OINV ORDER BY "CardCode"',
    'SELECT COUNT(DISTINCT "CardCode") AS "Clientes" FROM OINV WHERE "CANCELED" <> \'Y\'',
    'SELECT MIN("DocDate"), MAX("DocDate") FROM OINV',
    'SELECT "DocCur", SUM(CASE WHEN "DocStatus" = \'O\' THEN "DocTotal" ELSE 0 END) AS "Abiertas", SUM(CASE "DocStatus" WHEN \'C\' THEN "DocTotal" ELSE 0 END) AS "Cerradas" FROM OINV GROUP BY "DocCur" ORDER BY "DocCur"',
    'SELECT T0."CardName", SUM(T0."DocTotal") AS "Total" FROM OINV T0 GROUP BY T0."CardName" HAVING SUM(T0."DocTotal") > 3000 ORDER BY 2 DESC, 1',
    'SELECT QUARTER("DocDate") AS "Trimestre", SUM("DocTotal") FROM OINV GROUP BY QUARTER("DocDate") ORDER BY 1',
    'SELECT YEAR("DocDate") || \'-Q\' || TO_VARCHAR(FLOOR((MONTH("DocDate") - 1) / 3) + 1) AS "T", SUM("DocTotal") FROM OINV GROUP BY YEAR("DocDate") || \'-Q\' || TO_VARCHAR(FLOOR((MONTH("DocDate") - 1) / 3) + 1) ORDER BY 1',
    'SELECT DAYNAME("DocDate") AS "Día", COUNT(*) FROM OINV GROUP BY DAYNAME("DocDate") ORDER BY 1',
    'SELECT WEEKDAY("DocDate") AS "Día", COUNT(*) FROM OINV GROUP BY WEEKDAY("DocDate") ORDER BY 1',
    'SELECT YEAR("DocDate") AS "Año", "DocCur", SUM("DocTotal") FROM OINV GROUP BY ROLLUP(YEAR("DocDate"), "DocCur") ORDER BY 1, 2',
    'SELECT YEAR("DocDate") AS "Año", "DocCur", SUM("DocTotal") FROM OINV GROUP BY CUBE(YEAR("DocDate"), "DocCur") ORDER BY 1, 2',
    'SELECT "DocCur", "DocStatus", SUM("DocTotal") FROM OINV GROUP BY GROUPING SETS (("DocCur"), ("DocStatus"), ()) ORDER BY 1, 2',
    'SELECT LEFT("CardCode", 3) AS "P", COUNT(*) FROM OINV GROUP BY LEFT("CardCode", 3) ORDER BY 1',
    # Receivables
    'SELECT T0."CardName", SUM(T0."DocTotal" - T0."PaidToDate") AS "Saldo" FROM OINV T0 WHERE T0."DocStatus" = \'O\' AND T0."CANCELED" = \'N\' GROUP BY T0."CardName" ORDER BY "Saldo" DESC, T0."CardName"',
    'SELECT T0."DocNum", DAYS_BETWEEN(T0."DocDueDate", TO_DATE(\'2026-12-31\')) AS "Mora" FROM OINV T0 WHERE T0."DocStatus" = \'O\' ORDER BY "Mora" DESC, T0."DocNum"',
    'SELECT CASE WHEN DAYS_BETWEEN("DocDueDate", \'2026-12-31\') <= 0 THEN \'Al día\' WHEN DAYS_BETWEEN("DocDueDate", \'2026-12-31\') <= 30 THEN \'1-30\' WHEN DAYS_BETWEEN("DocDueDate", \'2026-12-31\') <= 60 THEN \'31-60\' ELSE \'Más de 60\' END AS "Rango", SUM("DocTotal" - "PaidToDate") AS "Saldo" FROM OINV WHERE "DocStatus" = \'O\' GROUP BY CASE WHEN DAYS_BETWEEN("DocDueDate", \'2026-12-31\') <= 0 THEN \'Al día\' WHEN DAYS_BETWEEN("DocDueDate", \'2026-12-31\') <= 30 THEN \'1-30\' WHEN DAYS_BETWEEN("DocDueDate", \'2026-12-31\') <= 60 THEN \'31-60\' ELSE \'Más de 60\' END ORDER BY 1',
    'SELECT COUNT(*) FROM OINV WHERE "DocDueDate" < CURRENT_DATE AND "DocStatus" = \'O\'',
    'SELECT COUNT(*) FROM OINV WHERE "DocDueDate" < ADD_DAYS(CURRENT_DATE, -30)',
    'SELECT COUNT(*) FROM OINV WHERE "DocDate" > ADD_YEARS(NOW(), -100)',
    'SELECT T0."CardCode", T0."CardName" FROM OCRD T0 WHERE NOT EXISTS (SELECT 1 FROM OINV T1 WHERE T1."CardCode" = T0."CardCode") ORDER BY T0."CardCode"',
    'SELECT T0."CardCode" FROM OCRD T0 WHERE T0."CardCode" NOT IN (SELECT "CardCode" FROM OINV WHERE YEAR("DocDate") = 2026) ORDER BY 1',
    'SELECT T0."CardCode", IFNULL(SUM(T1."DocTotal"), 0) AS "Pagos" FROM OCRD T0 LEFT JOIN ORCT T1 ON T1."CardCode" = T0."CardCode" GROUP BY T0."CardCode" ORDER BY T0."CardCode"',
    'SELECT T0."CardCode", COALESCE(T0."City", \'Sin ciudad\') AS "Ciudad" FROM OCRD T0 ORDER BY 1',
    'SELECT SUM("PaidToDate") / NULLIF(SUM("DocTotal"), 0) * 100 AS "Recaudo" FROM OINV',
    'SELECT T0."DocNum" FROM OINV T0 WHERE T0."Comments" IS NULL AND T0."DocTotal" > 1000 ORDER BY T0."DocNum"',
    'SELECT T0."DocNum" FROM OINV T0 WHERE T0."Comments" IS NOT NULL ORDER BY T0."DocNum" DESC LIMIT 5 OFFSET 5',
    # Items and stock
    'SELECT T0."ItemCode", T0."ItemName", T0."OnHand" FROM OITM T0 WHERE T0."OnHand" > 0 ORDER BY T0."OnHand" DESC, T0."ItemCode"',
    'SELECT T1."ItmsGrpNam", SUM(T0."OnHand" * T0."AvgPrice") AS "Valor" FROM OITM T0 INNER JOIN OITB T1 ON T0."ItmsGrpCod" = T1."ItmsGrpCod" GROUP BY T1."ItmsGrpNam" ORDER BY 2 DESC',
    'SELECT T0."ItemCode", T0."WhsCode", T0."OnHand" - T0."IsCommited" + T0."OnOrder" AS "Disponible" FROM OITW T0 WHERE T0."OnHand" < T0."MinStock" ORDER BY 1, 2',
    'SELECT T0."ItemCode", SUM(T0."Quantity") AS "Cantidad", SUM(T0."LineTotal") AS "Ventas" FROM INV1 T0 INNER JOIN OINV T1 ON T0."DocEntry" = T1."DocEntry" WHERE T1."CANCELED" = \'N\' GROUP BY T0."ItemCode" ORDER BY "Ventas" DESC, 1',
    'SELECT T3."ItmsGrpNam", SUM(T1."LineTotal") FROM OINV T0 INNER JOIN INV1 T1 ON T0."DocEntry" = T1."DocEntry" INNER JOIN OITM T2 ON T1."ItemCode" = T2."ItemCode" INNER JOIN OITB T3 ON T2."ItmsGrpCod" = T3."ItmsGrpCod" GROUP BY T3."ItmsGrpNam" ORDER BY T3."ItmsGrpNam"',
    'SELECT "ItemCode" FROM OITM WHERE "validFor" = \'Y\' AND "ItemCode" NOT IN (SELECT "ItemCode" FROM INV1) ORDER BY "ItemCode"',
    'SELECT "ItemCode" FROM OITM WHERE "ItemName" LIKE \'%culo 1%\' ORDER BY 1',
    'SELECT "ItemCode" FROM OITM WHERE UPPER("ItemName") LIKE UPPER(\'%artículo 1%\') ORDER BY 1',
    'SELECT "ItemCode" FROM OITM WHERE "ItemName" NOT LIKE \'%1%\' ORDER BY 1',
    'SELECT "ItemCode" FROM OITM WHERE "ItemName" LIKE_REGEXPR \'[0-9]{2}$\' ORDER BY 1',
    'SELECT "ItemCode" FROM OITM WHERE CONTAINS("ItemName", \'%culo 1%\') ORDER BY 1',
    'SELECT MOD(T0."ItmsGrpCod", 2), COUNT(*) FROM OITM T0 GROUP BY MOD(T0."ItmsGrpCod", 2) ORDER BY 1',
    'SELECT T0."ItemCode", T0."OnHand" FROM OITM T0 WHERE T0."OnHand" = (SELECT MAX("OnHand") FROM OITM)',
    'SELECT "ItemCode" FROM OITM WHERE "ItmsGrpCod" IN (100, 102) AND NOT "validFor" = \'N\' ORDER BY 1',
    # Accounting
    'SELECT T1."AcctName", SUM(T0."Debit") AS "Debe", SUM(T0."Credit") AS "Haber", SUM(T0."Debit" - T0."Credit") AS "Saldo" FROM JDT1 T0 INNER JOIN OACT T1 ON T0."Account" = T1."AcctCode" GROUP BY T1."AcctName" ORDER BY T1."AcctName"',
    'SELECT T0."Account", T0."RefDate", SUM(T0."Debit" - T0."Credit") OVER (PARTITION BY T0."Account" ORDER BY T0."RefDate", T0."TransId" ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS "Acumulado" FROM JDT1 T0 ORDER BY T0."Account", T0."RefDate", T0."TransId"',
    'SELECT A."AcctCode", B."AcctName" AS "Padre" FROM OACT A LEFT JOIN OACT B ON A."FatherNum" = B."AcctCode" ORDER BY A."AcctCode"',
    'SELECT LEFT("Account", 1) AS "Clase", SUM("Debit") FROM JDT1 GROUP BY LEFT("Account", 1) ORDER BY 1',
    # WITH, subqueries, sets
    'WITH V AS (SELECT YEAR("DocDate") AS "Y", SUM("DocTotal") AS "T" FROM OINV GROUP BY YEAR("DocDate")) SELECT A."Y", A."T", B."T" AS "Anterior", ROUND((A."T" - B."T") / B."T" * 100, 2) AS "Var" FROM V A LEFT JOIN V B ON B."Y" = A."Y" - 1 ORDER BY A."Y"',
    'WITH C AS (SELECT "CardCode", SUM("DocTotal") AS "T" FROM OINV GROUP BY "CardCode"), R AS (SELECT "CardCode", "T", RANK() OVER (ORDER BY "T" DESC) AS "N" FROM C) SELECT "CardCode", "T" FROM R WHERE "N" <= 5 ORDER BY "N", "CardCode"',
    'SELECT * FROM (SELECT "CardCode", "DocNum", ROW_NUMBER() OVER (PARTITION BY "CardCode" ORDER BY "DocDate" DESC, "DocNum") AS "RN" FROM OINV) X WHERE X."RN" = 1 ORDER BY X."CardCode"',
    'SELECT X."M", X."T", LAG(X."T", 1) OVER (ORDER BY X."M") AS "Prev", LEAD(X."T") OVER (ORDER BY X."M") AS "Next" FROM (SELECT TO_VARCHAR("DocDate", \'YYYY-MM\') AS "M", SUM("DocTotal") AS "T" FROM OINV GROUP BY TO_VARCHAR("DocDate", \'YYYY-MM\')) X ORDER BY X."M"',
    'SELECT "CardCode", "T", ROUND("T" * 100 / SUM("T") OVER (), 2) AS "Pct" FROM (SELECT "CardCode", SUM("DocTotal") AS "T" FROM OINV GROUP BY "CardCode") ORDER BY "T" DESC, "CardCode"',
    'SELECT "CardCode" FROM OINV UNION SELECT "CardCode" FROM ORCT ORDER BY "CardCode"',
    'SELECT \'Factura\' AS "Tipo", "DocTotal" FROM OINV WHERE "DocEntry" < 10 UNION ALL SELECT \'Pago\', "DocTotal" FROM ORCT WHERE "DocEntry" < 10 ORDER BY 1, 2',
    'SELECT "CardCode" FROM OCRD EXCEPT SELECT "CardCode" FROM OINV ORDER BY 1',
    'SELECT "CardCode" FROM OCRD MINUS SELECT "CardCode" FROM OINV ORDER BY 1',
    'SELECT "CardCode" FROM OINV INTERSECT SELECT "CardCode" FROM ORCT ORDER BY 1',
    'SELECT T0."CardCode", (SELECT COUNT(*) FROM OINV T1 WHERE T1."CardCode" = T0."CardCode") AS "N" FROM OCRD T0 ORDER BY 1',
    'SELECT T0."CardCode", X."N" FROM OCRD T0, (SELECT "CardCode", COUNT(*) AS "N" FROM OINV GROUP BY "CardCode") X WHERE X."CardCode" = T0."CardCode" ORDER BY 1',
    'SELECT T0."CardCode", X."DocNum" FROM OCRD T0, LATERAL (SELECT TOP 1 T1."DocNum" FROM OINV T1 WHERE T1."CardCode" = T0."CardCode" ORDER BY T1."DocTotal" DESC, T1."DocNum") X ORDER BY 1',
    'SELECT COUNT(*) FROM OSLP A CROSS JOIN OITB B',
    'SELECT COUNT(*) FROM OSLP A FULL OUTER JOIN OINV B ON A."SlpCode" = B."SlpCode"',
    'SELECT T0."DocNum" FROM OINV T0 WHERE T0."DocTotal" > ALL (SELECT AVG("DocTotal") FROM OINV GROUP BY "DocCur") ORDER BY 1',
    'SELECT T0."DocNum" FROM OINV T0 WHERE (T0."CardCode", T0."DocTotal") IN (SELECT "CardCode", MAX("DocTotal") FROM OINV GROUP BY "CardCode") ORDER BY 1',
    # Conversions, text and dates
    'SELECT CAST("DocTotal" AS DECIMAL(19,2)) AS T FROM OINV WHERE "DocEntry" < 10 ORDER BY "DocEntry"',
    'SELECT CAST("DocTotal" AS INTEGER), CAST("DocDate" AS DATE), CAST("DocNum" AS NVARCHAR(20)) FROM OINV WHERE "DocEntry" < 10 ORDER BY "DocEntry"',
    'SELECT CAST("DocTotal" AS REAL), CAST("DocTotal" AS DOUBLE), CAST("DocDate" AS SECONDDATE) FROM OINV WHERE "DocEntry" < 10 ORDER BY "DocEntry"',
    'SELECT TO_DECIMAL("DocTotal", 19, 2), TO_INTEGER("DocTotal"), TO_NVARCHAR("DocNum") FROM OINV WHERE "DocEntry" < 10 ORDER BY "DocEntry"',
    'SELECT TO_VARCHAR("DocDate", \'DD/MM/YYYY\') FROM OINV WHERE "DocEntry" < 10 ORDER BY "DocEntry"',
    'SELECT "CardCode" || \' - \' || "CardName" AS "Cliente" FROM OCRD ORDER BY 1',
    'SELECT CONCAT("CardCode", CONCAT(\' - \', "CardName")) FROM OCRD ORDER BY 1',
    'SELECT SUBSTRING("CardCode", 2, 3), LENGTH("CardName"), TRIM("CardName"), REPLACE("CardName", \'Cliente\', \'Cl.\') FROM OCRD ORDER BY "CardCode"',
    'SELECT SUBSTR_BEFORE("E_Mail", \'@\'), SUBSTR_AFTER("E_Mail", \'@\') FROM OCRD WHERE "E_Mail" IS NOT NULL ORDER BY 1',
    'SELECT INITCAP("CardName"), LPAD("GroupCode", 6, \'0\') FROM OCRD ORDER BY "CardCode"',
    'SELECT STRING_AGG("CardCode", \', \' ORDER BY "CardCode") AS "Lista" FROM OCRD',
    'SELECT "GroupCode", STRING_AGG("CardCode", \',\' ORDER BY "CardCode") FROM OCRD GROUP BY "GroupCode" ORDER BY 1',
    'SELECT LAST_DAY("DocDate"), NEXT_DAY("DocDate"), ISOWEEK("DocDate"), DAYOFMONTH("DocDate") FROM OINV WHERE "DocEntry" < 10 ORDER BY "DocEntry"',
    'SELECT MONTHS_BETWEEN("DocDate", "DocDueDate"), YEARS_BETWEEN("DocDate", \'2026-12-31\') FROM OINV WHERE "DocEntry" < 10 ORDER BY "DocEntry"',
    'SELECT MAP("DocStatus", \'O\', \'Abierta\', \'C\', \'Cerrada\', \'Otra\'), COUNT(*) FROM OINV GROUP BY MAP("DocStatus", \'O\', \'Abierta\', \'C\', \'Cerrada\', \'Otra\') ORDER BY 1',
    'SELECT ROUND(AVG("DocTotal"), 2), ROUND(STDDEV("DocTotal"), 2), MEDIAN("DocTotal") FROM OINV',
    'SELECT ROUND("DocTotal" / 3, 2), CEIL("DocTotal" / 3), FLOOR("DocTotal" / 3), ABS(-"DocTotal"), SIGN("DocTotal") FROM OINV WHERE "DocEntry" < 10 ORDER BY "DocEntry"',
    'SELECT GREATEST("DocTotal", "PaidToDate"), LEAST("DocTotal", "PaidToDate") FROM OINV WHERE "DocEntry" < 10 ORDER BY "DocEntry"',
    'SELECT NTILE(4) OVER (ORDER BY "DocTotal", "DocEntry") AS Q, "DocNum" FROM OINV ORDER BY 2',
    'SELECT "City", COUNT(*) FROM OCRD GROUP BY "City" ORDER BY "City" NULLS LAST',
    'SELECT "City", COUNT(*) FROM OCRD GROUP BY "City" ORDER BY "City" DESC NULLS FIRST',
    'SELECT "City", COUNT(*) FROM OCRD GROUP BY "City" ORDER BY "City"',
    'SELECT FIRST_VALUE("DocNum" ORDER BY "DocTotal" DESC, "DocNum") FROM OINV',
    'SELECT CURRENT_DATE, CURRENT_USER FROM DUMMY WHERE 1 = 0',
    'SELECT T0."DocNum" FROM OINV T0 WHERE TO_VARCHAR(T0."DocDate", \'YYYYMM\') = \'202603\' ORDER BY 1',
    'SELECT T0.* FROM OSLP T0 ORDER BY T0."SlpCode"',
    'SELECT * FROM OITB',
    'SELECT T0."DocNum" FROM OINV AS T0 WHERE T0."DocTotal" * 1.19 > 1500.50 AND (T0."DocStatus" = \'O\' OR T0."DocCur" = \'USD\') ORDER BY 1;',
    'SELECT PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY "DocTotal") FROM OINV',
    'SELECT CORR("DocTotal", "PaidToDate") FROM OINV WHERE 1 = 0',
    'SELECT SUM("DocTotal") FROM OINV WHERE "DocDate" >= ADD_DAYS(LAST_DAY(ADD_MONTHS(\'2026-06-15\', -1)), 1) AND "DocDate" <= LAST_DAY(\'2026-06-15\')',
    'SELECT SUM("DocTotal") FROM OINV WHERE "DocDate" >= TO_TIMESTAMP(\'2026-01-01 00:00:00\', \'YYYY-MM-DD HH24:MI:SS\')',
    'SELECT COUNT(*) FROM OINV WHERE SECONDS_BETWEEN("DocDate", CURRENT_TIMESTAMP) > 0 AND YEAR(CURRENT_DATE) > 2000',
    'SELECT COUNT(*) FROM OINV WHERE "DocDate" IS NOT NULL AND "DocStatus" != \'X\'',
    'SELECT GROUPING("DocCur"), "DocCur", SUM("DocTotal") FROM OINV GROUP BY ROLLUP("DocCur") ORDER BY 1, 2',
    'SELECT TO_DOUBLE(\'1.5\'), TO_TINYINT(3), TO_BIGINT(4), TO_TIME(\'10:00:00\'), TO_SECONDDATE(\'2026-01-01 10:00:00\') FROM DUMMY',
    'SELECT CAST(NULL AS DATE), TRUE FROM DUMMY WHERE 1 = 1',
    'SELECT BINTOHEX(TO_BINARY(\'a\')) FROM DUMMY',
    'SELECT SERIES_ROUND("DocDate", \'INTERVAL 1 MONTH\') AS "M", SUM("DocTotal") FROM OINV GROUP BY SERIES_ROUND("DocDate", \'INTERVAL 1 MONTH\') ORDER BY 1',
    'SELECT COUNT(*) FROM OINV T0 WHERE T0."DocDate" BETWEEN ADD_YEARS(\'2026-12-31\', -1) AND \'2026-12-31\' AND HOUR(T0."DocDate") = 0',
    'SELECT LOCATE("CardName", \' \'), UNICODE(\'A\'), ASCII(\'A\'), CHAR(65), LOWER(\'A\'), UCASE(\'a\'), LCASE(\'A\') FROM OCRD WHERE "CardCode" = \'C00001\'',
    'SELECT SUBSTR_REGEXPR(\'[0-9]+\' IN "CardName") FROM OCRD ORDER BY 1',
    'SELECT REPLACE_REGEXPR(\'[0-9]+\' IN "CardName" WITH \'#\') FROM OCRD ORDER BY 1',
    'SELECT OCCURRENCES_REGEXPR(\'e\' IN "CardName") FROM OCRD ORDER BY 1',
    'SELECT COUNT(*) FROM "SBO_ALL"."OINV" T0',
    # Syntax of HANA
    'SELECT COUNT(*) FROM OCRD WHERE "CardName" LIKE_REGEXPR \'CLIENTE 1\' FLAG \'i\'',
    'SELECT COUNT(*) FROM OCRD WHERE "CardName" NOT LIKE_REGEXPR \'1\'',
    'SELECT SUBSTR_REGEXPR(\'([0-9])\' FLAG \'i\' IN "CardName" FROM 1 OCCURRENCE 1 GROUP 1) FROM OCRD ORDER BY 1',
    'SELECT TRIM(LEADING \'C\' FROM "CardCode"), TRIM(\'C\' FROM "CardCode") FROM OCRD ORDER BY 1',
    'SELECT T0."CardCode", X."N" FROM OCRD T0 INNER JOIN LATERAL (SELECT COUNT(*) AS "N" FROM OINV T1 WHERE T1."CardCode" = T0."CardCode") X ON 1 = 1 ORDER BY 1',
    'SELECT COUNT(*) FROM OCRD WHERE CONTAINS(("CardName", "City"), \'%1%\')',
    'SELECT "DocCur", GROUPING_ID("DocCur"), SUM("DocTotal") FROM OINV GROUP BY CUBE("DocCur") ORDER BY 1, 2',
    'SELECT "DocCur", "DocStatus", COUNT(*) FROM OINV GROUP BY "DocCur", ROLLUP("DocStatus") ORDER BY 1, 2',
    'SELECT "CardCode" FROM OINV UNION (SELECT "CardCode" FROM ORCT INTERSECT SELECT "CardCode" FROM OCRD) ORDER BY 1',
    'SELECT TO_CHAR("DocDate", \'YYYY\') AS Y, SUM("DocTotal") FROM OINV GROUP BY TO_CHAR("DocDate", \'YYYY\') ORDER BY 1',
    'SELECT INSTR("CardName", \'e\'), CEILING(1.2), NDIV0(5, 0) FROM OCRD ORDER BY 1',
    'SELECT "DocNum" FROM OINV WHERE "DocDate" BETWEEN DATE\'2026-01-01\' AND DATE \'2026-02-28\' ORDER BY 1',
)  # fmt: skip
