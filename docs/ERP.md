# ERP databases: SAP, Odoo, Dynamics, Siesa, TOTVS, Oracle and more

An ERP asks hard questions: twelve months even if one had no sales, accounts inside accounts, the top 20 % of customers, subtotals. Refusing a valid one is a bug here, so we test both sides: that attacks do not pass, and that real questions do.

| ERP | Database | `dialect` | `default_schema` | Questions run on the real database |
|---|---|---|---|---:|
| SAP Business One | SAP HANA | `hana` | the company schema | 133 |
| SAP Business One | SQL Server | `tsql` | `dbo` | 77 |
| Odoo | PostgreSQL | `postgres` | `public` | 108 |
| ERPNext | MariaDB | `mariadb` | none | 15 |
| Oracle E-Business Suite | Oracle | `oracle` | `apps` | 17 |
| Dynamics 365 Business Central, NAV | SQL Server | `tsql` | `dbo` | 9 |
| Dynamics 365 Finance & Operations, AX | SQL Server | `tsql` | `dbo` | 9 |
| Siesa Enterprise | SQL Server | `tsql` | `dbo` | 9 |
| TOTVS Protheus | SQL Server | `tsql` | `dbo` | 6 |
| JD Edwards | Oracle | `oracle` | `proddta` | 6 |
| PeopleSoft | Oracle | `oracle` | `sysadm` | 5 |
| Dolibarr | MariaDB | `mariadb` | none | 6 |

**How they are tested.** Each question runs twice on an invented company group: guarded, on a database with the rows of every company, and as written, on a database that only holds one company. Both answers must be equal. Questions that depend on the clock or on chance only have to run. The tables have the public names of each ERP and a few of their columns; the ERPs themselves are not installed. In Business One and ERPNext, our invoice lines also have the company, which the real ones only keep in the invoice. The questions are in [`erp_questions.py`](https://github.com/jmmana/sqlguardllm/blob/main/tests/engines/erp_questions.py), [`more_erp_questions.py`](https://github.com/jmmana/sqlguardllm/blob/main/tests/engines/more_erp_questions.py) and [`hana_business.py`](https://github.com/jmmana/sqlguardllm/blob/main/tests/engines/hana_business.py), and CI repeats them.

## One policy per ERP

```python
from sqlguardllm import Guard, Policy

odoo = Guard(Policy(
    dialect="postgres",
    default_schema="public",  # accepts both sale_order and public.sale_order
    tables=["sale_order", "sale_order_line", "res_partner"],
    hidden_columns=["res_partner.signup_token"],
    row_filters={"sale_order": "company_id = {company}", "sale_order_line": "company_id = {company}"},
))
odoo.check("SELECT SUM(amount_total) FROM sale_order", {"company": 1})

business_one = Guard(Policy(
    dialect="tsql",
    default_schema="dbo",  # accepts both OINV and [dbo].[OINV]
    tables=["OINV", "INV1", "OCRD", "[@MY_TABLE]"],  # user tables go in brackets
    row_filters={"OINV": "BPLId = {branch}"},
))

erpnext = Guard(Policy(dialect="mariadb", tables=["`tabSales Invoice`"]))

# Business Central and NAV put the company in the name of the table: list only the tables of yours.
business_central = Guard(Policy(
    dialect="tsql",
    default_schema="dbo",
    tables=["[CRONUS$Customer$437dbf0e-84ff-417a-965d-ed2bb9650972]"],
))

dynamics = Guard(Policy(
    dialect="tsql",
    default_schema="dbo",
    tables=["CUSTTABLE", "CUSTINVOICEJOUR"],
    row_filters={"CUSTTABLE": "DATAAREAID = {company}", "CUSTINVOICEJOUR": "DATAAREAID = {company}"},
))

# Siesa, Protheus and JD Edwards name the company column after the table.
siesa = Guard(Policy(
    dialect="tsql",
    default_schema="dbo",
    tables=["t200_mm_terceros", "t350_co_docto_contable"],
    row_filters={
        "t200_mm_terceros": "f200_id_cia = {company}",
        "t350_co_docto_contable": "f350_id_cia = {company}",
    },
))
```

For SAP HANA see [HANA.md](HANA.md).

**Filter every table that holds rows of a company.** A table without a filter, such as the lines of an invoice, shows the rows of all of them.

## What they can ask

- **Months, days or numbers without data:** `generate_series` in PostgreSQL, `GENERATE_SERIES` or a recursive `WITH` in SQL Server, `CONNECT BY LEVEL` or a recursive `WITH` in Oracle.
- **JSON columns**, such as the translated names and the analytic distribution of Odoo: `->>`, `jsonb_each_text(...)`, `OPENJSON`, `JSON_TABLE`.
- **Lists:** `string_to_table`, `STRING_SPLIT`, `unnest`.
- **Percentages and ties:** `TOP 20 PERCENT`, `TOP 5 WITH TIES`, `FETCH FIRST 5 ROWS WITH TIES`. They keep their meaning, inside the row limit of the policy.
- **Trees, subtotals and pivots:** recursive `WITH`, `CONNECT BY`, `ROLLUP`, `CUBE`, `PIVOT`, `UNPIVOT`.

The arguments of those functions follow the same rules as any column: a hidden one is refused there too.

## What is refused on purpose

- Two statements in one, such as `SET NOCOUNT ON; SELECT ...` or `DECLARE @d ...; SELECT ...`. Ask the model for a single query.
- Another database, such as `OtherCompany.dbo.OINV`, unless the policy lists it with its full name.
- `NATURAL JOIN` over a table with hidden columns.
- A table function that is not one of the above, because it can read any table.

Is a valid question refused? [Tell us](https://github.com/jmmana/sqlguardllm/issues): we treat it as a bug.
