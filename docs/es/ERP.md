# Bases de datos de ERP: SAP, Odoo, Dynamics, Siesa, TOTVS, Oracle y más

Un ERP hace preguntas difíciles: los doce meses aunque uno no tenga ventas, cuentas dentro de cuentas, el 20 % de los mejores clientes, subtotales. Aquí, rechazar una consulta válida es un error, así que probamos los dos lados: que los ataques no pasen y que las preguntas reales sí.

## Empieza con `init`

`sqlguardllm init` escribe una política inicial para tu ERP. Es [experimental](EXPERIMENTAL.md): puede cambiar en una versión menor.

```bash
pip install "sqlguardllm[yaml]"
sqlguardllm init --list          # los ERP
sqlguardllm init --erp odoo      # escribe policy.yaml
sqlguardllm check --policy policy.yaml --context '{"company": 1}' 'SELECT COUNT(*) AS n FROM sale_order'
```

La política tiene las tablas por las que la gente pregunta, un filtro por fila en las tablas de una sola empresa, algunas columnas ocultas y un límite de 1000 filas. El comando también muestra (en inglés):

- las **tablas compartidas**: no tienen filtro, así que todas las empresas las ven;
- las tablas que **dejó fuera**;
- notas sobre tu ERP;
- un comando `sqlguardllm check` para probar.

| Opción | Qué hace |
|---|---|
| `--list` | Muestra los ERP. |
| `--erp NAME` | El ERP, de la lista. |
| `--db URL` | Lee los nombres de las tablas y columnas de tu base, nunca una fila. Deja fuera lo que la base no tiene y añade el `schema` a la política. Es opcional. La variable `DATABASE_URL` **no** se lee. |
| `--prefix TEXT` | Lo que llevan los nombres de las tablas: la empresa en Business Central y NAV, el grupo en Protheus, `llx_` en Dolibarr. |
| `--single-company` | Quita los filtros por fila. Solo para una base con una empresa. |
| `--default-schema NAME` | El esquema de las tablas. Con `--db`, solo se lee ese esquema. Si no lo pasas, el habitual del ERP (está en la política) o el de la conexión. |
| `--output FILE` | El archivo que se escribe, `.yaml` o `.json` (por defecto `policy.yaml`). `-` lo imprime. |
| `--force` | Reemplaza el archivo si existe. Sin esta opción, nunca se sobrescribe. |

Un archivo `.yaml` necesita PyYAML (`sqlguardllm[yaml]`). `--output policy.json` funciona sin él.

Para comparar la plantilla con tu base, instala el extra `db` y el controlador de tu base:

```bash
pip install "sqlguardllm[db,yaml]"
sqlguardllm init --erp odoo --db "$ERP_URL" --default-schema public --force
```

Con `--db` también queda fuera una tabla que no tiene la columna de su filtro, o que son las líneas de una tabla que quedó fuera. Lee esa lista: puede incluir una tabla que personalizaste.

## Revisa la política

**Una plantilla es un punto de partida, no una garantía.** Cada ERP está personalizado. Antes de que un agente use la política:

- **Tablas.** Las que no están en la lista siguen cerradas. Añade las que necesites, con su filtro.
- **Tablas compartidas.** Comprueba que todas las empresas puedan ver todas sus filas.
- **Columnas.** Las plantillas ocultan muy pocas columnas, y algunas ninguna. Añade a `hidden_columns` tus cuentas bancarias, sueldos, contraseñas y datos personales.
- **Contexto.** Tu aplicación da el valor de `{company}`, según el usuario autenticado. Nunca lo tomes del modelo. Quien trabaja en varias empresas pasa una lista: `{"company": [1, 3]}`.

| `--erp` | ERP | `{company}` es |
|---|---|---|
| `odoo` | Odoo | `company_id`. Los contactos, productos, oportunidades y ubicaciones sin empresa los ven todas. |
| `sap-business-one` | SAP Business One en SQL Server | la sucursal (`BPLId`). Sin sucursales, usa `--single-company`. Los saldos y existencias de `OCRD`, `OITM` y `OACT` son totales de todas las sucursales. |
| `sap-business-one-hana` | SAP Business One en SAP HANA | la sucursal (`BPLId`). Pasa además `--default-schema` con el esquema de tu empresa. |
| `sap-s4hana` | SAP S/4HANA | la sociedad (`BUKRS`). `{client}` es el mandante (`MANDT`). **Todavía no se ha ejecutado en una base real.** |
| `dynamics-365-business-central` | Dynamics 365 Business Central | sin filtro: la empresa va en el nombre de la tabla. Usa `--prefix`. |
| `dynamics-nav` | Dynamics NAV | sin filtro: la empresa va en el nombre de la tabla. Usa `--prefix`. |
| `dynamics-365-finance` | Dynamics 365 Finance & Operations, AX | `DATAAREAID`, como `usmf`. La libreta de direcciones (`DIRPARTYTABLE`) es compartida. |
| `siesa` | Siesa Enterprise | la compañía (`f..._id_cia`). |
| `totvs-protheus` | TOTVS Protheus | la sucursal (filial), como `01`. `--prefix` es el grupo. Las filas marcadas como borradas no se leen nunca. |
| `erpnext` | ERPNext | el nombre en `company`. |
| `dolibarr` | Dolibarr | la `entity`. En MySQL, cambia `dialect` a `mysql`. |
| `oracle-ebs` | Oracle E-Business Suite | la unidad operativa (`ORG_ID`). |
| `jd-edwards` | JD Edwards EnterpriseOne | la compañía del documento, como texto: `00001`. |
| `peoplesoft` | PeopleSoft | la unidad de negocio. |

Las plantillas siguientes son **más nuevas y no se han ejecutado en una base real**. Sus nombres salen de código y manuales públicos. Usa `--db`, que deja fuera lo que tu base no tenga, y cuéntanos qué falta:

| `--erp` | ERP | `{company}` es |
|---|---|---|
| `aspel-sae` | Aspel SAE en SQL Server | sin filtro: la empresa es el número al final de las tablas. Usa `--prefix`, como `01`. |
| `contpaqi-comercial` | CONTPAQi Comercial Premium | sin filtro: una base por empresa. |
| `dynamics-gp` | Dynamics GP | sin filtro: una base por empresa. |
| `epicor-kinetic` | Epicor Kinetic | la `Company`, como texto. |
| `profit-plus` | Profit Plus | sin filtro: una base por empresa. |
| `sage-300` | Sage 300 | sin filtro: una base por empresa. |
| `sankhya` | Sankhya | el `CODEMP`. En SQL Server, cambia `dialect` a `tsql`. |
| `senior-erp` | Senior ERP (Sapiens) | el `CodEmp`. En Oracle, cambia `dialect` a `oracle`. |
| `softland` | Softland ERP (Exactus) | sin filtro: un esquema por empresa. Usa `--default-schema`. |
| `tango-gestion` | Tango Gestión | sin filtro: una base por empresa. |

Sin `--prefix`, Business Central y NAV usan la empresa de demostración `CRONUS International Ltd_`:

```bash
sqlguardllm init --erp dynamics-365-business-central --prefix "Mi Empresa" --output bc.yaml
```

## Úsala en Python

```python
from sqlguardllm import Guard, Policy

guard = Guard(Policy.from_file("policy.yaml"))  # de: sqlguardllm init --erp sap-business-one
result = guard.check("SELECT SUM(DocTotal) FROM OINV", {"company": 1})
print(result.sql)  # solo las facturas de la sucursal 1
```

El archivo es tuyo y puedes editarlo. Por ejemplo, una tabla de usuario de Business One va entre corchetes, en `tables` y, si tiene filas de una empresa, en `row_filters`:

```yaml
tables:
- OINV
- '[@MI_TABLA]'
row_filters:
  OINV: BPLId IN ({company})
  '[@MI_TABLA]': U_BPLId IN ({company})
```

Para SAP HANA, mira [HANA.md](HANA.md).

## Líneas de un documento

Las líneas de una factura muchas veces no dicen de qué empresa son. La factura sí. Filtra las líneas a través de la factura:

```yaml
dialect: tsql
tables: [OINV, INV1]
row_filters:
  OINV: BPLId IN ({company})
  INV1: DocEntry IN (SELECT DocEntry FROM OINV)
```

El guard mete dentro el filtro de `OINV`, así que `INV1` solo da las líneas de las facturas de esa sucursal. Es la única subconsulta que acepta un filtro por fila: `columna IN (SELECT clave FROM tabla_padre)`.

- La tabla padre debe estar en `tables` y tener su propio filtro. Ese filtro puede pasar por otra tabla padre.
- `NOT IN` y cualquier otra subconsulta se rechazan al cargar la política: dentro no puede haber `WHERE`, cruces ni alias.
- Con las [escrituras controladas](../WRITES.md) (experimentales), se rechaza el `INSERT` en una tabla filtrada así.

**Pon un filtro en cada tabla que tenga filas de una empresa.** Una tabla sin filtro muestra las filas de todas.

## Qué está probado

El guard ejecuta preguntas reales de estos ERP:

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

**Cómo se prueban.** Cada pregunta se ejecuta con una política escrita a mano y con la plantilla de `init`. Lo hace dos veces sobre un grupo de empresas inventado: protegida, en una base con las filas de todas las empresas, y tal como está escrita, en una base que solo tiene una. Las dos respuestas deben ser iguales. Las preguntas que dependen del reloj o del azar solo tienen que ejecutarse. Las tablas llevan los nombres públicos de cada ERP y algunas de sus columnas; los ERP no están instalados. En Business One y ERPNext, nuestras líneas de factura también llevan la empresa, que los de verdad solo guardan en la factura. Las preguntas están en [`erp_questions.py`](https://github.com/jmmana/sqlguardllm/blob/main/tests/engines/erp_questions.py), [`more_erp_questions.py`](https://github.com/jmmana/sqlguardllm/blob/main/tests/engines/more_erp_questions.py) y [`hana_business.py`](https://github.com/jmmana/sqlguardllm/blob/main/tests/engines/hana_business.py), y el CI las repite.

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
