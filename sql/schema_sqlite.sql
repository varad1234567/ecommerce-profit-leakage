PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS dim_date (
  date_key INTEGER PRIMARY KEY, full_date TEXT NOT NULL UNIQUE,
  year INTEGER NOT NULL, month INTEGER NOT NULL, year_month TEXT NOT NULL,
  quarter INTEGER NOT NULL, is_weekend INTEGER NOT NULL CHECK (is_weekend IN (0,1))
);
CREATE TABLE IF NOT EXISTS dim_geography (
  geography_key INTEGER PRIMARY KEY, region TEXT NOT NULL, state TEXT NOT NULL,
  UNIQUE(region, state)
);
CREATE TABLE IF NOT EXISTS dim_customers (
  customer_key INTEGER PRIMARY KEY, customer_id TEXT NOT NULL UNIQUE,
  customer_name TEXT NOT NULL, email TEXT NOT NULL, phone TEXT NOT NULL,
  address TEXT NOT NULL, customer_segment TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS dim_products (
  product_key INTEGER PRIMARY KEY, product_id TEXT NOT NULL UNIQUE, sku TEXT NOT NULL UNIQUE,
  product_name TEXT NOT NULL, category TEXT NOT NULL,
  unit_price INTEGER NOT NULL CHECK (unit_price > 0), unit_cost INTEGER NOT NULL CHECK (unit_cost > 0)
);
CREATE TABLE IF NOT EXISTS fact_sales (
  sale_key INTEGER PRIMARY KEY, order_id TEXT NOT NULL, line_number INTEGER NOT NULL,
  order_date_key INTEGER NOT NULL REFERENCES dim_date(date_key),
  geography_key INTEGER NOT NULL REFERENCES dim_geography(geography_key),
  customer_key INTEGER NOT NULL REFERENCES dim_customers(customer_key),
  product_key INTEGER NOT NULL REFERENCES dim_products(product_key),
  quantity INTEGER NOT NULL CHECK (quantity > 0), unit_price INTEGER NOT NULL,
  gross_sales INTEGER NOT NULL, discount_amount INTEGER NOT NULL, cogs INTEGER NOT NULL,
  shipping_cost INTEGER NOT NULL, returned_qty INTEGER NOT NULL, restocked_qty INTEGER NOT NULL,
  refund_amount INTEGER NOT NULL, net_profit INTEGER NOT NULL, is_first_order INTEGER NOT NULL CHECK (is_first_order IN (0,1)),
  UNIQUE(order_id, line_number)
);
CREATE TABLE IF NOT EXISTS fact_returns (
  return_key INTEGER PRIMARY KEY, return_id TEXT NOT NULL UNIQUE,
  sale_key INTEGER NOT NULL REFERENCES fact_sales(sale_key),
  return_date_key INTEGER NOT NULL REFERENCES dim_date(date_key),
  returned_qty INTEGER NOT NULL, restocked_qty INTEGER NOT NULL, refund_amount INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS etl_rejects (
  reject_key INTEGER PRIMARY KEY, source_table TEXT NOT NULL, source_row_id TEXT NOT NULL,
  rejection_reason TEXT NOT NULL, raw_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ml_anomalies (
  anomaly_key INTEGER PRIMARY KEY, sku TEXT NOT NULL, event_date TEXT NOT NULL,
  primary_region TEXT NOT NULL, score REAL NOT NULL, drivers_json TEXT NOT NULL, model_version TEXT NOT NULL
);
-- Supports monthly views and date-filtered sales scans.
CREATE INDEX IF NOT EXISTS ix_sales_date ON fact_sales(order_date_key);
-- Supports SKU aggregation and margin-ranked product reporting.
CREATE INDEX IF NOT EXISTS ix_sales_product ON fact_sales(product_key);
-- Supports regional profitability filters and joins.
CREATE INDEX IF NOT EXISTS ix_sales_geo ON fact_sales(geography_key);
-- Supports customer first-order cohort calculations.
CREATE INDEX IF NOT EXISTS ix_sales_customer ON fact_sales(customer_key, order_date_key, order_id);
-- Supports return reconciliation by sale line.
CREATE INDEX IF NOT EXISTS ix_returns_sale ON fact_returns(sale_key);
-- Supports regional shipping winsorization audit queries.
CREATE INDEX IF NOT EXISTS ix_orders_geo_date ON dim_geography(region, state);
