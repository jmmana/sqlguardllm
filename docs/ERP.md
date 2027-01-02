# ERP databases: SAP, Odoo, Dynamics, Siesa, TOTVS, Oracle and more

An ERP asks hard questions: twelve months even if one had no sales, accounts inside accounts, the top 20 % of customers, subtotals. Refusing a valid one is a bug here, so we test both sides: that attacks do not pass, and that real questions do.

## Start with `init`

`sqlguardllm init` writes a starter policy for your ERP. It is [experimental](EXPERIMENTAL.md): it can change in a minor release.

```bash
pip install "sqlguardllm[yaml]"
sqlguardllm init --list          # the ERPs
sqlguardllm init --erp odoo      # writes policy.yaml
sqlguardllm check --policy policy.yaml --context '{"company": 1}' 'SELECT COUNT(*) AS n FROM sale_order'
```

The policy lists the tables people ask about, a row filter for the tables of one company, some columns to hide and a limit of 1000 rows. The command also prints:

- the **shared tables**: they have no filter, so every company sees them;
- the tables **left out**;
- notes about your ERP;
- a `sqlguardllm check` command to try.

| Option | What it does |
|---|---|
| `--list` | Shows the ERPs. |
| `--erp NAME` | The ERP, from the list. |
| `--db URL` | Reads the names of tables and columns of your database, never a row. Leaves out what the database does not have and adds the `schema` to the policy. Optional. The `DATABASE_URL` variable is **not** read. |
| `--prefix TEXT` | What the names of the tables carry: the company in Business Central and NAV, the group in Protheus, `llx_` in Dolibarr. |
| `--single-company` | Leaves the row filters out. Only for a database with one company. |
| `--default-schema NAME` | The schema of the tables. With `--db`, only this schema is read. Without it, the usual one of the ERP (see the policy), or the one of the connection. |
| `--output FILE` | The file to write, `.yaml` or `.json` (default `policy.yaml`). `-` prints it. |
| `--force` | Replaces the file if it exists. Without it, an existing file is never overwritten. |

A `.yaml` file needs PyYAML (`sqlguardllm[yaml]`). `--output policy.json` works without it.

To check the preset against your own database, install the `db` extra and the driver of your database:

```bash
pip install "sqlguardllm[db,yaml]"
sqlguardllm init --erp odoo --db "$ERP_URL" --default-schema public --force
```

With `--db`, a table is also left out if it does not have the column of its filter, or if it is the lines of a table that was left out. Read that list: a customized table can be in it.

## Review the policy

**A preset is a start, not a guarantee.** Every ERP is customized. Before an agent uses the policy:

- **Tables.** Tables that are not listed stay closed. Add the ones you need, with their filter.
- **Shared tables.** Check that every company may see all their rows.
- **Columns.** The presets hide only a few columns, and some hide none. Add bank accounts, pay, passwords and personal data of yours to `hidden_columns`.
- **Context.** Your application gives the value of `{company}`, from the signed-in user. Never take it from the model. Whoever works in several companies passes a list: `{"company": [1, 3]}`.

| `--erp` | ERP | `{company}` is |
|---|---|---|
| `odoo` | Odoo | `company_id`. Partners, products, leads and locations without a company are visible to all. |
| `sap-business-one` | SAP Business One on SQL Server | the branch (`BPLId`). Without branches, use `--single-company`. Balances and stock of `OCRD`, `OITM` and `OACT` are totals of all the branches. |
| `sap-business-one-hana` | SAP Business One on SAP HANA | the branch (`BPLId`). Also pass `--default-schema` with the schema of your company. |
| `sap-s4hana` | SAP S/4HANA | the company code (`BUKRS`). `{client}` is the SAP client (`MANDT`). **Not run on a real database yet.** |
| `dynamics-365-business-central` | Dynamics 365 Business Central | no filter: the company is in the table name. Use `--prefix`. |
| `dynamics-nav` | Dynamics NAV | no filter: the company is in the table name. Use `--prefix`. |
| `dynamics-365-finance` | Dynamics 365 Finance & Operations, AX | `DATAAREAID`, such as `usmf`. The address book (`DIRPARTYTABLE`) is shared. |
| `siesa` | Siesa Enterprise | the company (`f..._id_cia`). |
| `totvs-protheus` | TOTVS Protheus | the branch (filial), such as `01`. `--prefix` is the group. Rows marked as deleted are never read. |
| `erpnext` | ERPNext | the `company` name. |
| `dolibarr` | Dolibarr | the `entity`. On MySQL, change `dialect` to `mysql`. |
| `oracle-ebs` | Oracle E-Business Suite | the operating unit (`ORG_ID`). |
| `jd-edwards` | JD Edwards EnterpriseOne | the document company, as text: `00001`. |
| `peoplesoft` | PeopleSoft | the business unit. |

The presets below are **newer and have not been run on a real database**. Their names come from public code and manuals. Use `--db`, which leaves out what your database does not have, and tell us what is missing:

| `--erp` | ERP | `{company}` is |
|---|---|---|
| `aspel-sae` | Aspel SAE on SQL Server | no filter: the company is the number at the end of the tables. Use `--prefix`, such as `01`. |
| `contpaqi-comercial` | CONTPAQi Comercial Premium | no filter: one database per company. |
| `dynamics-gp` | Dynamics GP | no filter: one database per company. |
| `epicor-kinetic` | Epicor Kinetic | the `Company`, as text. |
| `profit-plus` | Profit Plus | no filter: one database per company. |
| `sage-300` | Sage 300 | no filter: one database per company. |
| `sankhya` | Sankhya | the `CODEMP`. On SQL Server, change `dialect` to `tsql`. |
| `senior-erp` | Senior ERP (Sapiens) | the `CodEmp`. On Oracle, change `dialect` to `oracle`. |
| `softland` | Softland ERP (Exactus) | no filter: one schema per company. Use `--default-schema`. |
| `tango-gestion` | Tango Gestión | no filter: one database per company. |

Without `--prefix`, Business Central and NAV use the demo company `CRONUS International Ltd_`:

```bash
sqlguardllm init --erp dynamics-365-business-central --prefix "My Company" --output bc.yaml
```

## Use it in Python

```python
from sqlguardllm import Guard, Policy

guard = Guard(Policy.from_file("policy.yaml"))  # from: sqlguardllm init --erp sap-business-one
result = guard.check("SELECT SUM(DocTotal) FROM OINV", {"company": 1})
print(result.sql)  # only the invoices of branch 1
```

The file is yours to edit. For example, a user table of Business One goes in brackets, in `tables` and, if it holds rows of a company, in `row_filters`:

```yaml
tables:
- OINV
- '[@MY_TABLE]'
row_filters:
  OINV: BPLId IN ({company})
  '[@MY_TABLE]': U_BPLId IN ({company})
```

For SAP HANA see [HANA.md](HANA.md).

## Lines of a document

The lines of an invoice often do not say which company they are. The invoice does. Filter the lines through the invoice:

```yaml
dialect: tsql
tables: [OINV, INV1]
row_filters:
  OINV: BPLId IN ({company})
  INV1: DocEntry IN (SELECT DocEntry FROM OINV)
```

The guard puts the filter of `OINV` inside, so `INV1` only gives the lines of invoices of that branch. This is the only subquery a row filter accepts: `column IN (SELECT key FROM parent_table)`.

- The parent table must be in `tables` and have its own filter. That filter can go through another parent.
- `NOT IN` and any other subquery are refused when the policy loads: no `WHERE`, join or alias inside.
- With [controlled writes](WRITES.md) (experimental), `INSERT` into a table filtered this way is refused.

**Filter every table that holds rows of a company.** A table without a filter shows the rows of all of them.

## What is tested

The guard runs real questions of these ERPs:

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

**How they are tested.** Each question runs with a policy written by hand and with the preset of `init`. It runs twice on an invented company group: guarded, on a database with the rows of every company, and as written, on a database that only holds one company. Both answers must be equal. Questions that depend on the clock or on chance only have to run. The tables have the public names of each ERP and a few of their columns; the ERPs themselves are not installed. In Business One and ERPNext, our invoice lines also have the company, which the real ones only keep in the invoice. The questions are in [`erp_questions.py`](https://github.com/jmmana/sqlguardllm/blob/main/tests/engines/erp_questions.py), [`more_erp_questions.py`](https://github.com/jmmana/sqlguardllm/blob/main/tests/engines/more_erp_questions.py) and [`hana_business.py`](https://github.com/jmmana/sqlguardllm/blob/main/tests/engines/hana_business.py), and CI repeats them.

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
