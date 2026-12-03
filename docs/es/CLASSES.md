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

Lee **solo nombres de tablas y columnas, nunca una fila**, e imprime los `data_classes` y `column_classes` que conviene agregar, como un parche para que lo revises. Las columnas que la `--policy` ya oculta, enmascara, clasifica o descarta con `not_sensitive` se omiten. `--format json`, `--schema`, `--include` y `--exclude` funcionan como en `Policy.from_database`. Necesita `pip install "sqlguardllm[db]"` y el driver de tu base de datos.

Las clases que propone: `email`, `phone`, `national_id` (`curp`, `rfc`, `nss`, `ssn`, `dni`, `nit`...), `card_number`, `bank_account` (`clabe`, `iban`...) y `credential`. Una última palabra que describe el dato en vez de contenerlo (`email_verified`, `card_type`) no cuenta.

## Lo que no cubre

- **Solo nombres.** Una columna sensible con nombre inocente (`contact`, `notes`) no se encuentra, y una inofensiva puede marcarse (`network_docs.rfc_number` arriba). Revisa la propuesta. Comprobar valores (por ejemplo formatos de correo, Luhn de tarjetas, CURP y CLABE sobre una muestra acotada) todavía no está construido.
- **Columnas completas.** No se ven los valores sensibles dentro de una columna JSON o de texto libre.
- **Inferencia con agregados.** Una clase oculta o enmascara una columna; no impide que alguien deduzca un valor con `COUNT` o `SUM` sobre ella. Véase el [modelo de amenazas](../THREAT_MODEL.md).
- Los clientes de Node.js y .NET todavía no exponen `data_classes` en las explicaciones.
