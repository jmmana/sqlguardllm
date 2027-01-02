# ruff: noqa: E501
"""What people ask of Odoo, SAP Business One, ERPNext and Oracle E-Business Suite, in SQL.

A few public table and column names of each ERP, over invented rows. A question that starts with
``~`` depends on the clock, on chance or on an order it does not give: it only has to run.
"""

from __future__ import annotations

import datetime as dt
import random

from hana_business import COLUMNS as B1_COLUMNS
from hana_business import rows as b1_rows

Rows = dict[str, list[tuple[object, ...]]]
COMPANY = 1  # the company whose rows the guarded user may read
_START = dt.datetime(2025, 1, 1)

# The last column of every filtered table is the company. Partners, product templates and
# locations without one belong to every company.
ODOO_COLUMNS: dict[str, dict[str, str]] = {
    "res_partner": {
        "id": "int",
        "name": "text",
        "active": "bool",
        "signup_token": "text",
        "company_id": "int",
    },
    "product_category": {"id": "int", "name": "text", "parent_id": "int", "parent_path": "text"},
    "product_template": {"id": "int", "name": "json", "categ_id": "int", "company_id": "int"},
    "product_product": {"id": "int", "product_tmpl_id": "int"},
    "stock_location": {"id": "int", "usage": "text", "company_id": "int"},
    "sale_order": {
        "id": "int",
        "name": "text",
        "partner_id": "int",
        "date_order": "ts",
        "state": "text",
        "amount_total": "num",
        "company_id": "int",
    },
    "sale_order_line": {
        "id": "int",
        "order_id": "int",
        "product_id": "int",
        "product_uom_qty": "num",
        "price_subtotal": "num",
        "company_id": "int",
    },
    "account_move": {
        "id": "int",
        "name": "text",
        "partner_id": "int",
        "move_type": "text",
        "state": "text",
        "payment_state": "text",
        "invoice_date_due": "date",
        "amount_residual": "num",
        "company_id": "int",
    },
    "account_move_line": {
        "id": "int",
        "move_id": "int",
        "account_id": "int",
        "date": "date",
        "debit": "num",
        "credit": "num",
        "analytic_distribution": "json",
        "company_id": "int",
    },
    "stock_quant": {
        "id": "int",
        "product_id": "int",
        "location_id": "int",
        "quantity": "num",
        "company_id": "int",
    },
}
ERPNEXT_COLUMNS: dict[str, dict[str, str]] = {
    "tabSales Invoice": {
        "name": "text",
        "customer": "text",
        "posting_date": "date",
        "due_date": "date",
        "grand_total": "num",
        "outstanding_amount": "num",
        "docstatus": "int",
        "company": "int",
    },
    "tabSales Invoice Item": {
        "name": "text",
        "parent": "text",
        "item_code": "text",
        "qty": "num",
        "company": "int",
    },
}
EBS_COLUMNS: dict[str, dict[str, str]] = {
    "ap_suppliers": {"vendor_id": "int", "vendor_name": "text", "parent_id": "int"},
    "ap_invoices_all": {
        "invoice_id": "int",
        "invoice_num": "text",
        "vendor_id": "int",
        "invoice_date": "date",
        "invoice_amount": "num",
        "status": "text",
        "org_id": "int",
    },
}
BUSINESS_ONE_COLUMNS = B1_COLUMNS


def odoo_rows() -> Rows:
    pick = random.Random(1)
    data: Rows = {name: [] for name in ODOO_COLUMNS}
    data["res_partner"] = [
        (n, f"{'ab'[n % 2]}cliente {n} SAS", n % 5 != 0, f"tok-{n}", (None, 1, 2)[n % 3])
        for n in range(1, 13)
    ]
    data["product_category"] = [
        (1, "Todo", None, "1/"),
        (2, "Mesas", 1, "1/2/"),
        (3, "Sillas", 1, "1/3/"),
        (4, "Altas", 3, "1/3/4/"),
    ]
    for n in range(1, 9):
        name = f'{{"en_US": "Table {n}"' + (f', "es_CO": "Mesa {n}"}}' if n % 2 else "}")
        data["product_template"].append((n, name, 1 + n % 4, (None, 1, 2)[n % 3]))
        data["product_product"].append((n, n))
    data["stock_location"] = [(1, "internal", None), (2, "internal", 2), (3, "customer", 1)]
    line = 0
    for n in range(1, 121):
        company, partner = 1 + n % 3, pick.randint(1, 10)
        day = _START + dt.timedelta(days=pick.randrange(700), hours=pick.randrange(24))
        total = pick.randint(1, 300) * 10
        state = ("draft", "sale", "done", "cancel")[n % 4]
        data["sale_order"].append((n, f"S{n:05d}", partner, day, state, total, company))
        for _ in range(1 + n % 3):
            line += 1
            product, quantity = pick.randint(1, 8), pick.randint(1, 9)
            data["sale_order_line"].append((line, n, product, quantity, quantity * 7, company))
        paid = n % 2 == 0
        kind = "out_invoice" if n % 5 else "out_refund"
        data["account_move"].append(
            (
                n,
                f"INV/{n}",
                partner,
                kind,
                "posted",
                "paid" if paid else "not_paid",
                day.date(),
                0 if paid else total,
                company,
            )
        )
        share = f'{{"{1 + n % 3}": 60.0, "9": 40.0}}' if n % 2 else None
        data["account_move_line"].append((2 * n, n, 1305, day.date(), total, 0, share, company))
        data["account_move_line"].append(
            (2 * n + 1, n, 4135, day.date(), 0, total - n % 2, None, company)
        )
        data["stock_quant"].append((n, 1 + n % 8, 1 + n % 2, pick.randint(0, 50), company))
    return data


def erpnext_rows() -> Rows:
    pick = random.Random(2)
    data: Rows = {name: [] for name in ERPNEXT_COLUMNS}
    for n in range(1, 91):
        day = (_START + dt.timedelta(days=pick.randrange(700))).date()
        total = pick.randint(1, 90) * 10
        customer = f"{'ABC'[n % 3]} cliente {pick.randint(1, 6)}"
        data["tabSales Invoice"].append(
            (
                f"SINV-{n}",
                customer,
                day,
                day + dt.timedelta(days=30),
                total,
                total if n % 2 else 0,
                n % 3,
                1 + n % 4,
            )
        )
        data["tabSales Invoice Item"].append(
            (f"IT-{n}", f"SINV-{n}", f"ART-{n % 7}", n % 5, 1 + n % 4)
        )
    return data


def ebs_rows() -> Rows:
    pick = random.Random(3)
    data: Rows = {name: [] for name in EBS_COLUMNS}
    data["ap_suppliers"] = [
        (n, f"Proveedor {n}", None if n < 3 else 1 + n % 2) for n in range(1, 11)
    ]
    for n in range(1, 101):
        day = (_START + dt.timedelta(days=pick.randrange(700))).date()
        data["ap_invoices_all"].append(
            (
                n,
                f"FV-{n}",
                pick.randint(1, 8),
                day,
                pick.randint(1, 90) * 10,
                "AB"[n % 2],
                1 + n % 3,
            )
        )
    return data


def business_one_rows() -> Rows:
    return b1_rows()


ODOO: tuple[str, ...] = (
    "SELECT date_trunc('month', date_order) AS mes, SUM(amount_total) FROM sale_order WHERE state IN ('sale','done') GROUP BY 1 ORDER BY 1",
    "SELECT p.name, SUM(l.price_subtotal) AS total FROM sale_order_line l JOIN sale_order o ON o.id = l.order_id JOIN res_partner p ON p.id = o.partner_id GROUP BY p.name ORDER BY total DESC LIMIT 10",
    "SELECT pt.name->>'es_CO' AS producto, SUM(l.product_uom_qty) FROM sale_order_line l JOIN product_product pp ON pp.id = l.product_id JOIN product_template pt ON pt.id = pp.product_tmpl_id GROUP BY pt.name->>'es_CO'",
    "SELECT COALESCE(pt.name->>'es_CO', pt.name->>'en_US') AS producto FROM product_template pt",
    "SELECT pt.name::jsonb->>'en_US' FROM product_template pt",
    "SELECT DISTINCT ON (partner_id) partner_id, name, date_order FROM sale_order ORDER BY partner_id, date_order DESC",
    "SELECT COUNT(*) FILTER (WHERE state = 'draft') AS borrador, COUNT(*) FILTER (WHERE state = 'sale') AS venta FROM sale_order",
    "~ SELECT partner_id, SUM(amount_residual) FROM account_move WHERE move_type = 'out_invoice' AND payment_state <> 'paid' AND invoice_date_due < CURRENT_DATE GROUP BY partner_id",
    "~ SELECT SUM(CASE WHEN CURRENT_DATE - invoice_date_due BETWEEN 1 AND 30 THEN amount_residual ELSE 0 END) AS d30 FROM account_move",
    "SELECT g.mes, COALESCE(SUM(o.amount_total),0) FROM generate_series('2026-01-01'::date, '2026-12-01'::date, interval '1 month') AS g(mes) LEFT JOIN sale_order o ON date_trunc('month', o.date_order) = g.mes GROUP BY g.mes ORDER BY g.mes",
    "~ SELECT * FROM sale_order WHERE date_order >= NOW() - INTERVAL '30 days'",
    "SELECT to_char(date_order, 'YYYY-MM') AS mes, COUNT(*) FROM sale_order GROUP BY 1",
    "SELECT (date_order AT TIME ZONE 'UTC' AT TIME ZONE 'America/Bogota')::date AS dia, SUM(amount_total) FROM sale_order GROUP BY 1",
    "WITH RECURSIVE c AS (SELECT id, name, parent_id FROM product_category WHERE parent_id IS NULL UNION ALL SELECT h.id, h.name, h.parent_id FROM product_category h JOIN c ON c.id = h.parent_id) SELECT * FROM c",
    "WITH v AS (SELECT partner_id, SUM(amount_total) AS t FROM sale_order GROUP BY partner_id) SELECT p.name, v.t, RANK() OVER (ORDER BY v.t DESC) FROM v JOIN res_partner p ON p.id = v.partner_id",
    "SELECT mes, total, total - LAG(total) OVER (ORDER BY mes) AS dif FROM (SELECT date_trunc('month', date_order) AS mes, SUM(amount_total) AS total FROM sale_order GROUP BY 1) t",
    "SELECT p.name, u.name, u.date_order FROM res_partner p CROSS JOIN LATERAL (SELECT o.name, o.date_order FROM sale_order o WHERE o.partner_id = p.id ORDER BY o.date_order DESC LIMIT 1) u",
    "SELECT p.name FROM res_partner p WHERE NOT EXISTS (SELECT 1 FROM sale_order o WHERE o.partner_id = p.id)",
    "SELECT partner_id, string_agg(name, ', ' ORDER BY name) FROM sale_order GROUP BY partner_id",
    "SELECT partner_id, array_agg(DISTINCT state) FROM sale_order GROUP BY partner_id",
    "SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY amount_total) FROM sale_order",
    "SELECT state, COUNT(*) FROM sale_order GROUP BY ROLLUP(state)",
    "SELECT state, EXTRACT(YEAR FROM date_order) AS y, SUM(amount_total) FROM sale_order GROUP BY GROUPING SETS ((state), (EXTRACT(YEAR FROM date_order)), ())",
    "SELECT * FROM (WITH t AS (SELECT id FROM sale_order) SELECT * FROM t) x",
    "SELECT name FROM res_partner WHERE name ILIKE '%sas%' AND active IS TRUE",
    "SELECT name FROM res_partner WHERE name ~* '^a'",
    "SELECT id FROM sale_order WHERE partner_id = ANY(ARRAY[1,2,3])",
    "SELECT id FROM product_category WHERE parent_path LIKE '1/%'",
    "SELECT ROUND(AVG(amount_total)::numeric, 2) FROM sale_order",
    "SELECT ROUND(100.0 * SUM(amount_total) / NULLIF(SUM(SUM(amount_total)) OVER (), 0), 2) FROM sale_order GROUP BY partner_id",
    "SELECT jsonb_object_keys(name) FROM product_template",
    "SELECT l.account_id, SUM(l.debit - l.credit) AS saldo FROM account_move_line l JOIN account_move m ON m.id = l.move_id WHERE m.state = 'posted' GROUP BY l.account_id HAVING SUM(l.debit - l.credit) <> 0",
    "SELECT SUM(debit) OVER w FROM account_move_line WINDOW w AS (PARTITION BY account_id ORDER BY date)",
    "SELECT id FROM sale_order ORDER BY date_order DESC NULLS LAST FETCH FIRST 5 ROWS ONLY",
    "SELECT kv.key, kv.value FROM account_move_line l, jsonb_each_text(l.analytic_distribution) AS kv",
    "SELECT q.product_id, SUM(q.quantity) FROM stock_quant q JOIN stock_location s ON s.id = q.location_id AND s.usage = 'internal' GROUP BY q.product_id",
    "~ SELECT age(CURRENT_DATE, date_order) FROM sale_order",
    "SELECT partner_id FROM sale_order EXCEPT SELECT partner_id FROM account_move",
    "SELECT x.a FROM (VALUES (1),(2)) AS x(a)",
    "SELECT row_to_json(t) FROM (SELECT state, COUNT(*) AS n FROM sale_order GROUP BY state) t",
    'SELECT "sale_order"."id", "sale_order"."name" FROM "sale_order" LEFT JOIN "res_partner" AS "sale_order__partner_id" ON ("sale_order"."partner_id" = "sale_order__partner_id"."id") WHERE ("sale_order"."state" IN (\'sale\', \'done\')) ORDER BY "sale_order"."date_order" DESC, "sale_order"."id" DESC LIMIT 80',
    "SELECT id FROM erp_all.sale_order",
    "SELECT make_date(EXTRACT(YEAR FROM date_order)::int, 1, 1), COUNT(*) FROM sale_order GROUP BY 1",
    "SELECT split_part(name, '/', 1), regexp_replace(name, '[^0-9]', '', 'g') FROM sale_order",
    "SELECT concat_ws(' - ', name, state) FROM sale_order",
    "SELECT bool_or(state = 'sale'), bool_and(amount_total > 0), every(amount_total > 0) FROM sale_order",
    "SELECT mode() WITHIN GROUP (ORDER BY state) FROM sale_order",
    "SELECT id FROM sale_order WHERE partner_id IS DISTINCT FROM 3",
    "SELECT id FROM sale_order WHERE name SIMILAR TO '(S|P)%'",
    "SELECT id FROM sale_order WHERE (date_order, date_order) OVERLAPS (DATE '2026-01-01', DATE '2026-02-01')",
    "WITH t AS MATERIALIZED (SELECT id FROM sale_order) SELECT COUNT(*) FROM t",
    "WITH t AS NOT MATERIALIZED (SELECT id FROM sale_order) SELECT COUNT(*) FROM t",
    "SELECT width_bucket(amount_total, 0, 1000, 5), COUNT(*) FROM sale_order GROUP BY 1",
    "SELECT x.v FROM unnest(ARRAY[1,2,3]) AS x(v)",
    "SELECT x.v, x.n FROM unnest(ARRAY['a','b']) WITH ORDINALITY AS x(v, n)",
    "~ SELECT d::date FROM generate_series((SELECT MIN(date_order) FROM sale_order), CURRENT_DATE, '1 month') d",
    "~ SELECT d::date FROM generate_series(CURRENT_DATE - INTERVAL '6 days', CURRENT_DATE, INTERVAL '1 day') AS d",
    "SELECT n FROM generate_series(1, 12) AS n",
    "SELECT to_char(make_date(2026, n, 1), 'Mon'), COALESCE(SUM(amount_total), 0) FROM generate_series(1, 12) n LEFT JOIN sale_order o ON EXTRACT(MONTH FROM o.date_order) = n GROUP BY n ORDER BY n",
    "WITH meses AS (SELECT generate_series('2026-01-01'::date, '2026-12-01'::date, '1 month')::date AS m) SELECT m FROM meses",
    'SELECT * FROM jsonb_array_elements_text(\'["a","b"]\'::jsonb) AS e',
    "SELECT r.id, e.value FROM account_move_line r CROSS JOIN jsonb_each_text(r.analytic_distribution) e",
    "SELECT r.id, e.key::int, e.value::numeric FROM account_move_line r CROSS JOIN LATERAL jsonb_each_text(r.analytic_distribution) AS e(key, value)",
    "SELECT t.id FROM sale_order t JOIN string_to_table('1,2', ',') s ON s::int = t.id",
    "SELECT s FROM regexp_split_to_table('a b', ' ') s",
    "SELECT date_part('week', date_order), COUNT(*) FROM sale_order GROUP BY 1",
    "~ SELECT justify_days(age(now(), date_order)) FROM sale_order",
    "~ SELECT SUM(amount_total) FROM sale_order WHERE date_order::date BETWEEN date_trunc('year', CURRENT_DATE)::date AND CURRENT_DATE",
    "~ SELECT *, COUNT(*) OVER () AS total FROM sale_order LIMIT 20 OFFSET 40",
    "SELECT o.* FROM sale_order o JOIN (SELECT partner_id, MAX(date_order) d FROM sale_order GROUP BY partner_id) u ON u.partner_id = o.partner_id AND u.d = o.date_order",
    "SELECT partner_id, SUM(amount_total) FROM sale_order GROUP BY CUBE(partner_id)",
    "SELECT SUM(amount_total) OVER (PARTITION BY partner_id ORDER BY date_order ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) FROM sale_order",
    "SELECT SUM(amount_total) OVER (ORDER BY date_order RANGE BETWEEN INTERVAL '30 days' PRECEDING AND CURRENT ROW) FROM sale_order",
    "SELECT first_value(name) OVER (PARTITION BY partner_id ORDER BY date_order DESC) FROM sale_order",
    "SELECT CASE WHEN amount_total > 1000 THEN 'A' WHEN amount_total > 100 THEN 'B' ELSE 'C' END AS abc, COUNT(*) FROM sale_order GROUP BY abc",
    "SELECT json_build_object('id', id, 'total', amount_total) FROM sale_order",
    "SELECT jsonb_agg(jsonb_build_object('s', state)) FROM sale_order",
    "SELECT name #>> '{es_CO}' FROM product_template",
    'SELECT name FROM product_template WHERE name @> \'{"es_CO":"Mesa"}\'',
    "SELECT name FROM product_template WHERE name ? 'es_CO'",
    "SELECT format('%s (%s)', name, state) FROM sale_order",
    "SELECT initcap(lower(name)), trim(both ' ' from name), position('a' in name), overlay(name placing 'x' from 1 for 1) FROM res_partner",
    "SELECT corr(amount_total, id), regr_slope(amount_total, id), stddev(amount_total) FROM sale_order",
    "SELECT id FROM sale_order WHERE partner_id NOT IN (SELECT id FROM res_partner WHERE active)",
    "SELECT ARRAY(SELECT id FROM sale_order ORDER BY id)",
    "SELECT GREATEST(amount_total, 0), LEAST(amount_total, 9), ABS(amount_total), CEIL(amount_total), TRUNC(amount_total, 1), MOD(id, 2), id % 2, 2 ^ 3 FROM sale_order",
    "SELECT partner_id, state, COUNT(*) FROM sale_order GROUP BY 1, 2 HAVING COUNT(*) > 1 ORDER BY 3 DESC, 1 NULLS FIRST",
    "~ SELECT id FROM sale_order TABLESAMPLE SYSTEM (10)",
    "SELECT COUNT(DISTINCT (partner_id, state)) FROM sale_order",
    'SELECT \'x\' AS "Año", amount_total AS "Total $" FROM sale_order',
    "~ SELECT EXTRACT(EPOCH FROM (now() - date_order)) / 86400 FROM sale_order",
    "~ SELECT CURRENT_TIMESTAMP, LOCALTIMESTAMP, CURRENT_TIME, clock_timestamp(), timezone('UTC', now())",
    "~ SELECT id FROM sale_order ORDER BY random() LIMIT 5",
    "SELECT partner_id FROM sale_order INTERSECT ALL SELECT partner_id FROM account_move",
    "(SELECT id FROM sale_order ORDER BY id LIMIT 1) UNION ALL (SELECT id FROM account_move ORDER BY id LIMIT 1)",
    "SELECT id /* comentario */ FROM sale_order -- fin",
    "SELECT id FROM sale_order;",
    "SELECT ntile(4) OVER (ORDER BY amount_total), cume_dist() OVER (ORDER BY amount_total) FROM sale_order",
    'SELECT name COLLATE "C" FROM res_partner ORDER BY name COLLATE "C"',
    "SELECT a.id FROM sale_order a FULL OUTER JOIN account_move m USING (partner_id)",
    "SELECT to_date('01/02/2026', 'DD/MM/YYYY'), to_number('1,2', '9G9'), to_timestamp(0)",
    "SELECT amount_total::money, id::text, '12'::integer, CAST(id AS varchar(5)) FROM sale_order",
    "SELECT md5(name), length(name), left(name, 3), right(name, 2), reverse(name), lpad(id::text, 5, '0') FROM sale_order",
    "SELECT EXISTS(SELECT 1 FROM sale_order WHERE amount_total > 5)",
    "SELECT percentile_disc(ARRAY[0.25, 0.5]) WITHIN GROUP (ORDER BY amount_total) FROM sale_order",
    "SELECT date_bin('15 minutes', date_order, TIMESTAMP '2026-01-01') FROM sale_order",
    "SELECT isfinite(date_order), date_order + 3 * INTERVAL '1 day', date_order::date - 3 FROM sale_order",
    "SELECT partner_id, COUNT(*) FROM sale_order GROUP BY partner_id ORDER BY COUNT(*) DESC FETCH FIRST 3 ROWS WITH TIES",
)

BUSINESS_ONE: tuple[str, ...] = (
    "SELECT TOP 10 CardCode, CardName, SUM(DocTotal) AS Total FROM OINV WHERE CANCELED = 'N' GROUP BY CardCode, CardName ORDER BY Total DESC",
    "SELECT TOP 10 WITH TIES CardCode, DocTotal FROM OINV ORDER BY DocTotal DESC",
    "SELECT FORMAT(DocDate, 'yyyy-MM') AS Mes, SUM(DocTotal) FROM OINV GROUP BY FORMAT(DocDate, 'yyyy-MM')",
    "SELECT YEAR(DocDate), MONTH(DocDate), SUM(DocTotal - VatSum) FROM [dbo].[OINV] GROUP BY YEAR(DocDate), MONTH(DocDate)",
    "SELECT T0.[DocNum], T0.[CardName], T1.[ItemCode] FROM OINV T0 INNER JOIN INV1 T1 ON T0.[DocEntry] = T1.[DocEntry]",
    "~ SELECT CardCode, DATEDIFF(day, DocDueDate, GETDATE()) AS Dias, DocTotal - PaidToDate AS Saldo FROM OINV WHERE DocTotal > PaidToDate",
    "~ SELECT CardCode, SUM(CASE WHEN DATEDIFF(dd, DocDueDate, GETDATE()) BETWEEN 0 AND 30 THEN DocTotal - PaidToDate ELSE 0 END) AS D30 FROM OINV GROUP BY CardCode",
    "~ SELECT * FROM OINV WHERE DocDate >= DATEADD(MONTH, -3, CAST(GETDATE() AS DATE))",
    "SELECT c.CardName, u.DocNum FROM OCRD c CROSS APPLY (SELECT TOP 1 DocNum FROM OINV o WHERE o.CardCode = c.CardCode ORDER BY DocDate DESC) u",
    "SELECT c.CardName, u.DocNum FROM OCRD c OUTER APPLY (SELECT TOP 1 DocNum FROM OINV o WHERE o.CardCode = c.CardCode ORDER BY DocDate DESC) u",
    "SELECT STRING_AGG(CardName, ', ') WITHIN GROUP (ORDER BY CardName) FROM OCRD",
    "SELECT ISNULL(SUM(DocTotal), 0) FROM OINV WHERE DocDate BETWEEN '20260101' AND '20261231'",
    "SELECT CONVERT(VARCHAR(10), DocDate, 103) FROM OINV",
    "SELECT IIF(DocStatus = 'O', 'Abierta', 'Cerrada'), COUNT(*) FROM OINV GROUP BY IIF(DocStatus = 'O', 'Abierta', 'Cerrada')",
    "SELECT CardCode, SUM(DocTotal) FROM OINV GROUP BY ROLLUP(CardCode)",
    "SELECT CardCode, SUM(DocTotal) FROM OINV GROUP BY CardCode WITH ROLLUP",
    "SELECT EOMONTH(DocDate), SUM(DocTotal) FROM OINV GROUP BY EOMONTH(DocDate)",
    "SELECT ItemCode, SUM(OnHand) FROM OITW GROUP BY ItemCode HAVING SUM(OnHand) > 0 ORDER BY 2 DESC OFFSET 0 ROWS FETCH NEXT 20 ROWS ONLY",
    "WITH v AS (SELECT CardCode, SUM(DocTotal) AS t FROM OINV GROUP BY CardCode) SELECT CardCode, t, t * 100.0 / SUM(t) OVER () AS pct FROM v",
    "SELECT CardCode, PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY DocTotal) OVER (PARTITION BY CardCode) FROM OINV",
    "SELECT Account, SUM(Debit - Credit) FROM JDT1 GROUP BY Account",
    "SELECT TRY_CAST(CardCode AS INT), DATENAME(month, DocDate), DATEPART(week, DocDate) FROM OINV",
    "SELECT CardCode FROM OCRD EXCEPT SELECT CardCode FROM OINV",
    "SELECT x.v FROM (VALUES (1),(2)) AS x(v)",
    "SELECT DATEFROMPARTS(YEAR(DocDate), MONTH(DocDate), 1) AS m, SUM(DocTotal) FROM OINV GROUP BY DATEFROMPARTS(YEAR(DocDate), MONTH(DocDate), 1)",
    "SELECT * FROM OCRD WHERE CardName COLLATE Latin1_General_CI_AI LIKE '%jose%'",
    "SELECT CardCode, STUFF((SELECT ', ' + ItemCode FROM INV1 i WHERE i.DocEntry = o.DocEntry FOR XML PATH('')), 1, 2, '') FROM OINV o",
    "SELECT T0.[DocNum] AS 'Factura', T0.[CardName] 'Cliente' FROM OINV T0",
    "SELECT Mes = MONTH(DocDate), Total = SUM(DocTotal) FROM OINV GROUP BY MONTH(DocDate)",
    "SELECT CardCode, [1] AS Ene, [2] AS Feb FROM (SELECT CardCode, MONTH(DocDate) AS M, DocTotal FROM OINV) s PIVOT (SUM(DocTotal) FOR M IN ([1],[2])) p",
    "SELECT CardCode, c, v FROM (SELECT CardCode, DocTotal, VatSum FROM OINV) s UNPIVOT (v FOR c IN (DocTotal, VatSum)) u",
    "SELECT T.CardCode, x.c, x.v FROM OINV T CROSS APPLY (VALUES ('Total', T.DocTotal), ('Iva', T.VatSum)) x(c, v)",
    "SELECT value FROM STRING_SPLIT('a,b', ',')",
    "SELECT T.DocNum FROM OINV T JOIN STRING_SPLIT('1,2', ',') s ON s.value = T.DocNum",
    "SELECT value FROM GENERATE_SERIES(1, 12)",
    "SELECT * FROM OPENJSON('[1,2]')",
    "WITH n AS (SELECT 1 AS m UNION ALL SELECT m + 1 FROM n WHERE m < 12) SELECT n.m, ISNULL(SUM(DocTotal), 0) FROM n LEFT JOIN OINV o ON MONTH(o.DocDate) = n.m GROUP BY n.m OPTION (MAXRECURSION 50)",
    "SELECT DocNum FROM OINV WHERE DocDate >= '2026-01-01T00:00:00' AND CardName LIKE N'%josé%'",
    "SELECT DocNum FROM dbo.OINV",
    "SELECT FORMAT(SUM(DocTotal), 'N2', 'es-CO'), FORMAT(SUM(DocTotal), 'C') FROM OINV",
    "SELECT DATEADD(DAY, 1 - DAY(DocDate), DocDate), DATEADD(mm, DATEDIFF(mm, 0, DocDate), 0), DATETRUNC(month, DocDate) FROM OINV",
    "SELECT CONCAT(CardCode, ' - ', CardName), CardCode + ' - ' + CardName, LEN(CardName), CHARINDEX('a', CardName), SUBSTRING(CardName, 1, 3), REPLACE(CardName, 'a', 'b'), LTRIM(RTRIM(CardName)), LEFT(CardName, 2), UPPER(CardName), REPLICATE('0', 3), TRIM(CardName) FROM OCRD",
    "SELECT CASE T0.DocStatus WHEN 'O' THEN 'Abierta' ELSE 'Cerrada' END FROM OINV T0",
    "SELECT CardCode, ROW_NUMBER() OVER (PARTITION BY CardCode ORDER BY DocDate DESC) AS rn, SUM(DocTotal) OVER (PARTITION BY CardCode ORDER BY DocDate ROWS UNBOUNDED PRECEDING) FROM OINV",
    "SELECT TOP 20 PERCENT CardCode FROM OINV ORDER BY DocTotal DESC",
    "~ SELECT TOP (5) CardCode FROM OINV",
    "~ SELECT DISTINCT TOP 5 CardCode FROM OINV",
    "SELECT CardCode FROM OINV GROUP BY GROUPING SETS ((CardCode), ())",
    "SELECT GROUPING(CardCode), SUM(DocTotal) FROM OINV GROUP BY CUBE(CardCode)",
    "SELECT CAST(DocTotal AS MONEY), CAST(DocTotal AS DECIMAL(19,2)), CONVERT(DATE, DocDate), CONVERT(NVARCHAR, DocNum), TRY_CONVERT(INT, CardCode) FROM OINV",
    "SELECT CHOOSE(MONTH(DocDate), 'Ene', 'Feb'), DATEPART(QUARTER, DocDate), DATENAME(dw, DocDate) FROM OINV",
    "SELECT ROUND(DocTotal, 2), CEILING(DocTotal), POWER(2, 3), DocNum % 2 FROM OINV",
    "SELECT (SELECT SUM(i.LineTotal) FROM INV1 i WHERE i.DocEntry = o.DocEntry) FROM OINV o",
    "~ SELECT CardCode FROM OCRD c WHERE NOT EXISTS (SELECT 1 FROM OINV o WHERE o.CardCode = c.CardCode AND o.DocDate >= DATEADD(day, -90, GETDATE()))",
    "SELECT * FROM OINV WHERE DocEntry IN (SELECT DocEntry FROM INV1 WHERE ItemCode = 'A')",
    "~ SELECT SYSDATETIME(), GETUTCDATE(), SYSUTCDATETIME(), CURRENT_TIMESTAMP",
    "SELECT DocDate AT TIME ZONE 'UTC' AT TIME ZONE 'SA Pacific Standard Time' FROM OINV",
    "SELECT LAG(DocTotal, 1, 0) OVER (ORDER BY DocDate) FROM OINV",
    "SELECT CardCode, SUM(DocTotal) FROM OINV GROUP BY CardCode ORDER BY SUM(DocTotal) DESC OFFSET 10 ROWS FETCH NEXT 10 ROWS ONLY",
    "SELECT o.DocNum FROM OINV o LEFT OUTER JOIN OCRD c ON c.CardCode = o.CardCode COLLATE DATABASE_DEFAULT",
    "SELECT NULLIF(DocTotal, 0), COALESCE(DocTotal, 0), ABS(DocTotal), SIGN(DocTotal) FROM OINV",
    "SELECT STDEV(DocTotal), VAR(DocTotal), COUNT_BIG(*), APPROX_COUNT_DISTINCT(CardCode) FROM OINV",
    "SELECT o.DocNum FROM OINV AS o INNER LOOP JOIN INV1 AS i ON i.DocEntry = o.DocEntry",
    "SELECT CardCode FROM OINV UNION SELECT CardCode FROM OCRD ORDER BY CardCode",
    "SELECT JSON_VALUE('{\"a\":1}', '$.a')",
    "SELECT CardCode FROM OINV FOR JSON PATH",
    "~ SELECT DATEDIFF_BIG(second, DocDate, GETDATE()), DATEFROMPARTS(2026,1,1), EOMONTH(DocDate, -1), ISDATE('x'), ISNUMERIC('1') FROM OINV",
    "~ SELECT SUM(DocTotal) FROM OINV WHERE YEAR(DocDate) = YEAR(GETDATE()) - 1;",
    "SELECT CardCode FROM OINV WHERE DocDate >= {d '2026-01-01'}",
    "SELECT WhsCode, IsCommited, OnHand - IsCommited + OnOrder AS Disponible FROM OITW WHERE OnHand <> 0",
    "SELECT SUM(DocTotal) OVER w FROM OINV WINDOW w AS (PARTITION BY CardCode)",
    "SELECT GREATEST(1, 2), LEAST(1, 2), TRANSLATE('a', 'a', 'b')",
    "SELECT TOP 10 PERCENT DocNum, DocTotal FROM OINV ORDER BY DocTotal DESC, DocNum",
    "SELECT TOP 3 WITH TIES SlpCode, COUNT(*) FROM OINV GROUP BY SlpCode ORDER BY COUNT(*) DESC",
    "SELECT TOP 5 PERCENT * FROM OINV ORDER BY DocNum",
    "SELECT DocNum FROM OINV WHERE DocDate >= {ts '2026-01-01 00:00:00'}",
    "WITH m AS (SELECT FatherNum, AcctCode, AcctName, 1 AS n FROM OACT WHERE FatherNum IS NULL UNION ALL SELECT a.FatherNum, a.AcctCode, a.AcctName, m.n + 1 FROM OACT a JOIN m ON a.FatherNum = m.AcctCode) SELECT * FROM m ORDER BY AcctCode",
)

ERPNEXT: tuple[str, ...] = (
    "SELECT si.name, si.customer, si.grand_total FROM `tabSales Invoice` si WHERE si.docstatus = 1 ORDER BY si.posting_date DESC LIMIT 20",
    "SELECT DATE_FORMAT(posting_date, '%Y-%m') AS mes, SUM(grand_total) FROM `tabSales Invoice` GROUP BY mes ORDER BY mes",
    "~ SELECT customer, SUM(outstanding_amount) FROM `tabSales Invoice` WHERE due_date < CURDATE() GROUP BY customer WITH ROLLUP",
    "SELECT customer, GROUP_CONCAT(DISTINCT name ORDER BY name SEPARATOR ', ') FROM `tabSales Invoice` GROUP BY customer",
    "~ SELECT DATEDIFF(CURDATE(), due_date), DATE_SUB(CURDATE(), INTERVAL 30 DAY), LAST_DAY(posting_date), QUARTER(posting_date), YEARWEEK(posting_date) FROM `tabSales Invoice`",
    "SELECT IFNULL(SUM(grand_total), 0), IF(docstatus = 1, 'a', 'b') FROM `tabSales Invoice` GROUP BY docstatus",
    "WITH RECURSIVE m AS (SELECT 1 AS n UNION ALL SELECT n + 1 FROM m WHERE n < 12) SELECT n FROM m",
    "SELECT j.v FROM JSON_TABLE('[1,2]', '$[*]' COLUMNS (v INT PATH '$')) AS j",
    "SELECT * FROM `tabSales Invoice` WHERE customer REGEXP '^A' AND name LIKE '%x%'",
    "SELECT SUM(grand_total) OVER (PARTITION BY customer ORDER BY posting_date) FROM `tabSales Invoice`",
    "~ SELECT STR_TO_DATE('01/02/2026', '%d/%m/%Y'), TIMESTAMPDIFF(MONTH, posting_date, NOW()), MONTHNAME(posting_date) FROM `tabSales Invoice`",
    "~ SELECT SQL_CALC_FOUND_ROWS name FROM `tabSales Invoice` LIMIT 10",
    "~ SELECT name FROM `tabSales Invoice` LIMIT 5, 10",
    "SELECT CONVERT(grand_total, DECIMAL(10,2)), CAST(grand_total AS SIGNED) FROM `tabSales Invoice`",
    "SELECT i.item_code, SUM(i.qty) FROM `tabSales Invoice Item` i STRAIGHT_JOIN `tabSales Invoice` s ON s.name = i.parent GROUP BY i.item_code",
)

EBS: tuple[str, ...] = (
    "SELECT TO_CHAR(invoice_date, 'YYYY-MM') mes, SUM(invoice_amount) FROM ap_invoices_all GROUP BY TO_CHAR(invoice_date, 'YYYY-MM')",
    "SELECT v.vendor_name, i.invoice_num FROM ap_suppliers v, ap_invoices_all i WHERE v.vendor_id = i.vendor_id(+)",
    "SELECT NVL(SUM(invoice_amount), 0), DECODE(status, 'A', 'Alta', 'Otro') FROM ap_invoices_all GROUP BY status",
    "SELECT LEVEL AS mes FROM DUAL CONNECT BY LEVEL <= 12",
    "~ SELECT ADD_MONTHS(TRUNC(SYSDATE, 'YYYY'), LEVEL - 1) m FROM DUAL CONNECT BY LEVEL <= 12",
    "SELECT LISTAGG(invoice_num, ', ') WITHIN GROUP (ORDER BY invoice_num) FROM ap_invoices_all GROUP BY vendor_id",
    "SELECT vendor_id, MAX(invoice_amount) KEEP (DENSE_RANK LAST ORDER BY invoice_date) FROM ap_invoices_all GROUP BY vendor_id",
    "SELECT * FROM (SELECT vendor_id, status, invoice_amount FROM ap_invoices_all) PIVOT (SUM(invoice_amount) FOR status IN ('A' AS a, 'B' AS b))",
    "~ SELECT invoice_num FROM ap_invoices_all WHERE invoice_date >= TO_DATE('2026-01-01', 'YYYY-MM-DD') AND invoice_date < DATE '2026-02-01' FETCH FIRST 10 ROWS ONLY",
    "~ SELECT MONTHS_BETWEEN(SYSDATE, invoice_date), LAST_DAY(invoice_date), NVL2(status, 1, 0), INSTR(invoice_num, '-'), RATIO_TO_REPORT(invoice_amount) OVER () FROM ap_invoices_all",
    "SELECT vendor_id, SUM(invoice_amount) FROM ap_invoices_all GROUP BY ROLLUP(vendor_id) MINUS SELECT vendor_id, 0 FROM ap_suppliers",
    "SELECT vendor_id, LPAD(' ', 2 * LEVEL) || vendor_name FROM ap_suppliers START WITH parent_id IS NULL CONNECT BY PRIOR vendor_id = parent_id",
    "SELECT EXTRACT(YEAR FROM invoice_date), SUM(invoice_amount) FROM erp_all.ap_invoices_all GROUP BY EXTRACT(YEAR FROM invoice_date)",
    "WITH n(m) AS (SELECT 1 FROM DUAL UNION ALL SELECT m + 1 FROM n WHERE m < 12) SELECT n.m, NVL(SUM(i.invoice_amount), 0) FROM n LEFT JOIN ap_invoices_all i ON EXTRACT(MONTH FROM i.invoice_date) = n.m GROUP BY n.m ORDER BY n.m",
    "SELECT vendor_id FROM ap_suppliers MINUS SELECT vendor_id FROM ap_invoices_all",
    "SELECT invoice_num FROM ap_invoices_all ORDER BY invoice_amount DESC, invoice_num FETCH FIRST 10 PERCENT ROWS ONLY",
    "SELECT j.v FROM JSON_TABLE('[1,2]', '$[*]' COLUMNS (v NUMBER PATH '$')) j",
)
