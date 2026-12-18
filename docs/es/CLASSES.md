# Clases de datos sensibles

*English: [CLASSES.md](../CLASSES.md)*

> Experimental: no está cubierto por la garantía de estabilidad de 1.x (véase [STABILITY.md](STABILITY.md)); puede cambiar en una versión menor.

En lugar de ocultar o enmascarar las columnas sensibles una por una, di una vez qué es un **tipo** de dato y qué se hace con él, y luego di qué columnas son de ese tipo.

```yaml
dialect: postgres
tables: [customers, staff, network_docs]
schema:
  customers: [id, name, email, rfc]
  staff: [id, clabe]

data_classes:
  email:       {action: mask, strategy: partial}
  national_id: {action: hide}     # RFC, CURP, NSS, SSN, DNI
  bank:        {action: hide}     # CLABE, IBAN

column_classes:
  customers.email: email
  customers.rfc: national_id
  staff.clabe: bank

not_sensitive:
  network_docs.rfc_number: "Número de RFC del IETF, no un RFC fiscal"
```

## Cómo se aplica

No hay un segundo camino de código. Al cargar la política, las clases se compilan en los mismos `hidden_columns` y `masked_columns` que el guard siempre ha aplicado, así que todo lo que ya hace con esas columnas sigue igual: alias, funciones, conversiones, `CONCAT`, `COALESCE`, `CASE`, funciones de ventana, subconsultas, CTE, `UNION` e intentos de filtrar por `WHERE`, `GROUP BY`, `ORDER BY` o `JOIN`. Un test ejecuta 23 consultas así en cinco dialectos y comprueba que una política con clases decide exactamente igual que su equivalente explícita.

- **`hide`** hace la columna inutilizable en cualquier parte de una consulta (`hidden_column`).
- **`mask`** permite seleccionarla pero la devuelve enmascarada, con una `strategy` (`null`, `redact`, `hash`, `partial`). Sin ella es `redact`.
- **Una entrada explícita gana.** Una columna escrita en `hidden_columns` o `masked_columns` conserva ese trato aunque su clase diga otra cosa.
- **`not_sensitive`** deja constancia, con una razón, de que una columna cuyo nombre parece sensible no lo es. [`sqlguardllm lint`](../DESIGN.md) deja de avisar sobre ella. Una columna no puede estar clasificada y en `not_sensitive` a la vez.

`Guard.explain()` y la herramienta `explain_query` informan qué clases lee una consulta, enmascaradas o no: `"data_classes": {"email": ["customers.email"]}`. El campo aparece solo si la política tiene clases.

## Encontrar las columnas: `sqlguardllm classify`

```bash
sqlguardllm classify --db "$DATABASE_URL" --policy policy.yaml > propuesta.yaml
```

Por defecto lee **solo nombres de tablas y columnas, nunca una fila**, e imprime los `data_classes` y `column_classes` que conviene agregar, como un parche para que lo revises. Las columnas que la `--policy` ya oculta, enmascara, clasifica o descarta con `not_sensitive` se omiten. `--format json`, `--schema`, `--include` y `--exclude` funcionan como en `Policy.from_database`. Necesita `pip install "sqlguardllm[db]"` y el driver de tu base de datos.

Las clases que propone: `email`, `phone`, `national_id` (`curp`, `rfc`, `nss`, `ssn`, `dni`, `nit`, `pasaporte`, `imss`...), `card_number` (`card`, `tarjeta`...), `bank_account` (`clabe`, `iban`, `numero_cuenta`...) y `credential`. Una palabra que describe el dato en vez de contenerlo no cuenta: la última en inglés (`email_verified`, `card_type`), la primera en español (`tipo_tarjeta`, `estado_tarjeta`, `fecha_curp`).

### Mirar los valores: `--sample N`

Los nombres no detectan una columna llamada `contact` que guarda correos. Con `--sample N` (de 1 a 1000) también mira hasta N valores de cada columna y los compara con la clase: forma de correo, el algoritmo de Luhn de una tarjeta, la forma de una CURP, un RFC o un SSN de EE. UU., el dígito verificador de una CLABE mexicana y la comprobación mod 97 de un IBAN. Se propone una clase cuando al menos el 80 % de los valores muestreados la cumplen y hay al menos 3. Los teléfonos y las credenciales no tienen comprobación de valores: quedan solo por nombre.

```text
column_classes:
  customers.contact: email        # values only (3 of 3 sampled)
  customers.tarjeta: card_number  # name and values (3 of 3 sampled)
  network_docs.rfc_number: national_id  # name only (values did not confirm it)
```

La última línea es lo importante: el nombre dice RFC, pero los valores son enteros comunes, así que probablemente es el falso positivo para el que existe [`not_sensitive`](#como-se-aplica).

Lee datos reales, así que está hecho con cautela:

- **Apagado por defecto.** Sin `--sample` no se lee ninguna fila (un test comprueba que ninguna sentencia toca una tabla de datos).
- **Acotado.** Un `SELECT ... WHERE col IS NOT NULL LIMIT N` por columna, nunca más de 1000 valores ni 500 columnas por ejecución.
- **Solo lectura.** Cada lectura corre en una transacción que se revierte, marcada de solo lectura (PostgreSQL, MySQL y SQLite) y, en PostgreSQL y MySQL, con un tiempo límite de 5 segundos. Usa igualmente un usuario de base de datos de solo lectura.
- **Nunca se imprime.** Los valores quedan en memoria para la comprobación y se descartan. La salida contiene solo la clase, los conteos y una nota sobre la evidencia; una columna que no se puede leer se omite sin mostrar el error, que puede llevar la URL de conexión.
- Las columnas que la `--policy` ya decide no se muestrean.

## Roles en un conjunto de políticas

Un rol puede cambiar lo que hace una clase, en un [conjunto de políticas](../DESIGN.md): `add: {data_classes: {email: {action: hide}}}` oculta los correos solo para ese rol, y `data_classes: {email: {action: mask, strategy: hash}}` reemplaza las clases del rol. **Ojo:** una clave que fija un rol *reemplaza* el valor heredado. Un rol que define `column_classes` pierde toda clasificación que no repita. Usa `add` para extender.

## Literales en una consulta: `literal_check`

Experimental. Las clases cubren columnas; un secreto también puede viajar *dentro* de la consulta (`WHERE name = '000-12-3456'`): el guardia la permite y el valor llega a la base y a su registro de consultas por los argumentos de la herramienta. `literal_check` la rechaza. Desactivado por defecto; sin él ninguna decisión cambia.

```yaml
literal_check:
  classes: [national_id, card_number, email, phone, credential]  # patrones de valor a buscar
  values: ["proyecto-interno-x"]        # valores que la aplicación declara sensibles (4+ caracteres)
  context_keys: [user.ssn, user.card]   # claves del contexto de confianza con valores sensibles
```

Se revisa cada literal de texto o número del árbol: WHERE, listas IN, CASE, argumentos de funciones, CTE, subconsultas y ramas de UNION. No se revisan los conteos de `LIMIT`, `OFFSET` ni `FETCH`. Una coincidencia rechaza la consulta con el código experimental `sensitive_literal`.

Clases: `national_id` (SSN con guiones o CURP), `card_number` (13 a 19 dígitos que pasan Luhn), `email`, `phone` (con `+` o separadores; una racha de dígitos sin más no cuenta), `bank_account` (CLABE o IBAN) y `credential` (formas conocidas: `sk_live_...`, `AKIA...`, tokens de GitHub y Slack, JWT). Los patrones se buscan dentro del literal, así que `LIKE '%000-12-3456%'` se detecta. `values` y `context_keys` se comparan sin distinguir mayúsculas, como subcadena; el contexto es el de confianza que recibe `check()`, nunca texto del modelo.

**Nunca se repite.** El mensaje, la sugerencia, la explicación y el evento de auditoría nombran solo la clase, nunca el literal.

Límites: un valor partido en varios literales o construido con una función no se ve; el `0x...` de sqlite llega como número con pérdida y no se decodifica; un SSN de 9 dígitos sin guiones es demasiado ambiguo; los valores de `INSERT`/`UPDATE` (`check_write`) y los argumentos de procedimientos no se revisan. Es una alarma sobre lo que escribe el modelo, no una prueba de que no hay datos privados en la consulta.

## Lo que no cubre

- **Nombres y, como mucho, una muestra.** Sin `--sample`, una columna sensible con nombre inocente (`contact`, `notes`) no se encuentra. Con él, solo se encuentra lo que reconocen las comprobaciones de valores, a partir de una muestra: una columna cuyos primeros 1000 valores están limpios puede tener uno sensible más adelante. Una columna inofensiva aún puede marcarse (`network_docs.rfc_number` arriba). Revisa la propuesta.
- **Columnas completas.** Una clase cubre una columna, no los valores dentro de ella: no se ven los valores sensibles en una columna JSON o de texto libre, y las comprobaciones de valores tampoco miran dentro.
- **Inferencia con agregados.** Una clase oculta o enmascara una columna; no impide que alguien deduzca un valor con `COUNT` o `SUM` sobre ella. Véase el [modelo de amenazas](THREAT_MODEL.md).
