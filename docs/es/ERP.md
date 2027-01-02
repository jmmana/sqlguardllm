# Bases de datos de ERP: SAP, Odoo, Dynamics, Siesa, TOTVS, Oracle y más

Un ERP hace preguntas difíciles: los doce meses aunque uno no tenga ventas, cuentas dentro de cuentas, el 20 % de los mejores clientes, subtotales. Aquí, rechazar una consulta válida es un error, así que probamos los dos lados: que los ataques no pasen y que las preguntas reales sí.

| ERP | Base de datos | `dialect` | `default_schema` | Preguntas ejecutadas en la base real |
|---|---|---|---|---:|
| SAP Business One | SAP HANA | `hana` | el esquema de la empresa | 133 |
| SAP Business One | SQL Server | `tsql` | `dbo` | 77 |
| Odoo | PostgreSQL | `postgres` | `public` | 108 |
| ERPNext | MariaDB | `mariadb` | ninguno | 15 |
| Oracle E-Business Suite | Oracle | `oracle` | `apps` | 17 |
| Dynamics 365 Business Central, NAV | SQL Server | `tsql` | `dbo` | 9 |
| Dynamics 365 Finance & Operations, AX | SQL Server | `tsql` | `dbo` | 9 |
| Siesa Enterprise | SQL Server | `tsql` | `dbo` | 9 |
| TOTVS Protheus | SQL Server | `tsql` | `dbo` | 6 |
| JD Edwards | Oracle | `oracle` | `proddta` | 6 |
| PeopleSoft | Oracle | `oracle` | `sysadm` | 5 |
| Dolibarr | MariaDB | `mariadb` | ninguno | 6 |

**Cómo se prueban.** Cada pregunta se ejecuta dos veces sobre un grupo de empresas inventado: protegida, en una base con las filas de todas las empresas, y tal como está escrita, en una base que solo tiene una. Las dos respuestas deben ser iguales. Las preguntas que dependen del reloj o del azar solo tienen que ejecutarse. Las tablas llevan los nombres públicos de cada ERP y algunas de sus columnas; los ERP no están instalados. En Business One y ERPNext, nuestras líneas de factura también llevan la empresa, que los de verdad solo guardan en la factura. Las preguntas están en [`erp_questions.py`](https://github.com/jmmana/sqlguardllm/blob/main/tests/engines/erp_questions.py), [`more_erp_questions.py`](https://github.com/jmmana/sqlguardllm/blob/main/tests/engines/more_erp_questions.py) y [`hana_business.py`](https://github.com/jmmana/sqlguardllm/blob/main/tests/engines/hana_business.py), y el CI las repite.

## Una política por ERP

```python
from sqlguardllm import Guard, Policy

odoo = Guard(Policy(
    dialect="postgres",
    default_schema="public",  # acepta sale_order y public.sale_order
    tables=["sale_order", "sale_order_line", "res_partner"],
    hidden_columns=["res_partner.signup_token"],
    row_filters={"sale_order": "company_id = {company}", "sale_order_line": "company_id = {company}"},
))
odoo.check("SELECT SUM(amount_total) FROM sale_order", {"company": 1})

business_one = Guard(Policy(
    dialect="tsql",
    default_schema="dbo",  # acepta OINV y [dbo].[OINV]
    tables=["OINV", "INV1", "OCRD", "[@MI_TABLA]"],  # las tablas de usuario van entre corchetes
    row_filters={"OINV": "BPLId = {branch}"},
))

erpnext = Guard(Policy(dialect="mariadb", tables=["`tabSales Invoice`"]))

# Business Central y NAV ponen la empresa en el nombre de la tabla: lista solo las de la tuya.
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

# En Siesa, Protheus y JD Edwards, la columna de la empresa cambia de nombre en cada tabla.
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

Para SAP HANA, mira [HANA.md](HANA.md).

**Pon un filtro en cada tabla que tenga filas de una empresa.** Una tabla sin filtro, como las líneas de una factura, muestra las filas de todas.

## Qué se puede preguntar

- **Meses, días o números sin datos:** `generate_series` en PostgreSQL, `GENERATE_SERIES` o un `WITH` recursivo en SQL Server, `CONNECT BY LEVEL` o un `WITH` recursivo en Oracle.
- **Columnas JSON**, como los nombres traducidos y la distribución analítica de Odoo: `->>`, `jsonb_each_text(...)`, `OPENJSON`, `JSON_TABLE`.
- **Listas:** `string_to_table`, `STRING_SPLIT`, `unnest`.
- **Porcentajes y empates:** `TOP 20 PERCENT`, `TOP 5 WITH TIES`, `FETCH FIRST 5 ROWS WITH TIES`. Conservan su significado, dentro del límite de filas de la política.
- **Árboles, subtotales y tablas dinámicas:** `WITH` recursivo, `CONNECT BY`, `ROLLUP`, `CUBE`, `PIVOT`, `UNPIVOT`.

Los argumentos de esas funciones siguen las mismas reglas que cualquier columna: una oculta también se rechaza ahí.

## Qué se rechaza a propósito

- Dos sentencias en una, como `SET NOCOUNT ON; SELECT ...` o `DECLARE @d ...; SELECT ...`. Pídele al modelo una sola consulta.
- Otra base de datos, como `OtraEmpresa.dbo.OINV`, salvo que la política la incluya con su nombre completo.
- `NATURAL JOIN` sobre una tabla con columnas ocultas.
- Una función de tabla que no sea de las anteriores, porque puede leer cualquier tabla.

¿Se rechaza una pregunta válida? [Cuéntanos](https://github.com/jmmana/sqlguardllm/issues): lo tratamos como un error.
