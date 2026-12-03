-- Fixture data for examples/catalog/. Small enough to check by hand.
--   t1 net sales: Jan (100-10)+(200-0)=290, Feb (150-15)+(50-0)=185, Mar 300-30=270.
--   Gross sales would be Jan 300, Feb 200, Mar 300: a changed metric shows up at once.
--   Tenant t2 has an invoice of 999 that tenant t1 must never see.
DROP TABLE IF EXISTS invoices;
DROP TABLE IF EXISTS customers;
CREATE TABLE customers (id INT PRIMARY KEY, tenant_id TEXT NOT NULL, name TEXT NOT NULL, email TEXT);
CREATE TABLE invoices (
  id INT PRIMARY KEY, tenant_id TEXT NOT NULL, customer_id INT NOT NULL, status TEXT NOT NULL,
  issued_at DATE NOT NULL, total NUMERIC(10, 2) NOT NULL, discount NUMERIC(10, 2) NOT NULL
);
INSERT INTO customers VALUES
  (1, 't1', 'Ana', 'ana@acme.test'),
  (2, 't1', 'Luis', 'luis@acme.test'),
  (3, 't2', 'Eva', 'eva@other.test');
INSERT INTO invoices VALUES
  (1, 't1', 1, 'paid', '2026-01-10', 100, 10),
  (2, 't1', 1, 'paid', '2026-01-20', 200, 0),
  (3, 't1', 2, 'paid', '2026-02-05', 150, 15),
  (4, 't1', 2, 'open', '2026-02-25', 50, 0),
  (5, 't1', 1, 'open', '2026-03-02', 300, 30),
  (6, 't2', 3, 'paid', '2026-01-15', 999, 99);
