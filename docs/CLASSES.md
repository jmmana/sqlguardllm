# Sensitive data classes

*Español: [es/CLASSES.md](es/CLASSES.md)*

> Experimental: not covered by the 1.x stability guarantee (see [STABILITY.md](STABILITY.md)); it may change in a minor release.

Instead of hiding or masking sensitive columns one by one, say once what a **kind** of data is and what happens to it, then say which columns are of that kind.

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
  network_docs.rfc_number: "IETF RFC number, not a tax ID"
```

## How it is enforced

There is no second code path. When the policy loads, the classes compile into the same `hidden_columns` and `masked_columns` the guard has always enforced, so everything it already does to those columns applies unchanged: aliases, functions, casts, `CONCAT`, `COALESCE`, `CASE`, window functions, subqueries, CTEs, `UNION`, and attempts to leak through `WHERE`, `GROUP BY`, `ORDER BY` or `JOIN`. A test runs 23 such queries in five dialects and checks that a class-based policy decides exactly like its explicit equivalent.

- **`hide`** makes the column unusable anywhere in a query (`hidden_column`).
- **`mask`** lets it be selected but returns it masked, with a `strategy` (`null`, `redact`, `hash`, `partial`). Without one it is `redact`.
- **An explicit entry wins.** A column written in `hidden_columns` or `masked_columns` keeps that treatment even when its class says something else.
- **`not_sensitive`** records, with a reason, that a column whose name looks sensitive is not. [`sqlguardllm lint`](DESIGN.md) stops warning about it. A column can't be both classified and `not_sensitive`.

`Guard.explain()` and the `explain_query` tool report which classes a query reads, masked or not: `"data_classes": {"email": ["customers.email"]}`. The field is present only when the policy has classes.

## Finding the columns: `sqlguardllm classify`

```bash
sqlguardllm classify --db "$DATABASE_URL" --policy policy.yaml > proposal.yaml
```

It reads **table and column names only, never a row**, and prints the `data_classes` and `column_classes` to add, as a patch for you to review. Columns the `--policy` already hides, masks, classifies or clears with `not_sensitive` are left out. `--format json`, `--schema`, `--include` and `--exclude` work as in `Policy.from_database`. Needs `pip install "sqlguardllm[db]"` and your database driver.

The classes it proposes: `email`, `phone`, `national_id` (`curp`, `rfc`, `nss`, `ssn`, `dni`, `nit`...), `card_number`, `bank_account` (`clabe`, `iban`...) and `credential`. A trailing word that describes the data instead of holding it (`email_verified`, `card_type`) is not a match.

## What it does not cover

- **Names only.** A sensitive column with an innocent name (`contact`, `notes`) is not found, and a harmless one can be flagged (`network_docs.rfc_number` above). Review the proposal. Checking values (for example email, card Luhn, CURP and CLABE formats on a bounded sample) is not built yet.
- **Whole columns.** Sensitive values inside a JSON or free-text column are not seen.
- **Inference through aggregates.** A class hides or masks a column; it does not stop someone from learning a value from `COUNT` or `SUM` over it. See the [threat model](THREAT_MODEL.md).
- The Node.js and .NET clients do not expose `data_classes` in explanations yet.
