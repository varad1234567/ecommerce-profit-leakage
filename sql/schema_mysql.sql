CREATE TABLE IF NOT EXISTS dim_date (
  date_key BIGINT PRIMARY KEY, full_date CHAR(10) NOT NULL UNIQUE,
  year INT NOT NULL, month INT NOT NULL, year_month CHAR(7) NOT NULL,
  quarter INT NOT NULL, is_weekend TINYINT NOT NULL
);
CREATE TABLE IF NOT EXISTS dim_geography (
  geography_key BIGINT PRIMARY KEY, region VARCHAR(80) NOT NULL, state VARCHAR(80) NOT NULL,
  UNIQUE KEY uq_geo_region_state(region, state)
);
CREATE TABLE IF NOT EXISTS dim_customers (
  customer_key BIGINT PRIMARY KEY, customer_id VARCHAR(32) NOT NULL UNIQUE,
  customer_name VARCHAR(120) NOT NULL, email VARCHAR(180) NOT NULL,
  phone VARCHAR(40) NOT NULL, address VARCHAR(180) NOT NULL, customer_segment VARCHAR(40) NOT NULL
);
CREATE TABLE IF NOT EXISTS dim_products (
  product_key BIGINT PRIMARY KEY, product_id VARCHAR(32) NOT NULL UNIQUE, sku VARCHAR(40) NOT NULL UNIQUE,
  product_name VARCHAR(160) NOT NULL, category VARCHAR(80) NOT NULL,
  unit_price BIGINT NOT NULL, unit_cost BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS fact_sales (
  sale_key BIGINT PRIMARY KEY, order_id VARCHAR(32) NOT NULL, line_number INT NOT NULL,
  order_date_key BIGINT NOT NULL, geography_key BIGINT NOT NULL, customer_key BIGINT NOT NULL, product_key BIGINT NOT NULL,
  quantity INT NOT NULL, unit_price BIGINT NOT NULL, gross_sales BIGINT NOT NULL, discount_amount BIGINT NOT NULL,
  cogs BIGINT NOT NULL, shipping_cost BIGINT NOT NULL, returned_qty INT NOT NULL, restocked_qty INT NOT NULL,
  refund_amount BIGINT NOT NULL, net_profit BIGINT NOT NULL, is_first_order TINYINT NOT NULL,
  UNIQUE KEY uq_sale_line(order_id, line_number),
  CONSTRAINT fk_sale_date FOREIGN KEY(order_date_key) REFERENCES dim_date(date_key),
  CONSTRAINT fk_sale_geo FOREIGN KEY(geography_key) REFERENCES dim_geography(geography_key),
  CONSTRAINT fk_sale_customer FOREIGN KEY(customer_key) REFERENCES dim_customers(customer_key),
  CONSTRAINT fk_sale_product FOREIGN KEY(product_key) REFERENCES dim_products(product_key)
);
CREATE TABLE IF NOT EXISTS fact_returns (
  return_key BIGINT PRIMARY KEY, return_id VARCHAR(40) NOT NULL UNIQUE, sale_key BIGINT NOT NULL,
  return_date_key BIGINT NOT NULL, returned_qty INT NOT NULL, restocked_qty INT NOT NULL, refund_amount BIGINT NOT NULL,
  CONSTRAINT fk_return_sale FOREIGN KEY(sale_key) REFERENCES fact_sales(sale_key),
  CONSTRAINT fk_return_date FOREIGN KEY(return_date_key) REFERENCES dim_date(date_key)
);
CREATE TABLE IF NOT EXISTS etl_rejects (
  reject_key BIGINT PRIMARY KEY, source_table VARCHAR(40) NOT NULL, source_row_id VARCHAR(80) NOT NULL,
  rejection_reason VARCHAR(80) NOT NULL, raw_json JSON NOT NULL
);
CREATE TABLE IF NOT EXISTS ml_anomalies (
  anomaly_key BIGINT PRIMARY KEY, sku VARCHAR(40) NOT NULL, event_date CHAR(10) NOT NULL,
  primary_region VARCHAR(80) NOT NULL, score DOUBLE NOT NULL, drivers_json JSON NOT NULL, model_version VARCHAR(80) NOT NULL
);
-- Supports monthly views and date-filtered sales scans.
CREATE INDEX ix_sales_date ON fact_sales(order_date_key);
-- Supports SKU aggregation and margin-ranked product reporting.
CREATE INDEX ix_sales_product ON fact_sales(product_key);
-- Supports regional profitability filters and joins.
CREATE INDEX ix_sales_geo ON fact_sales(geography_key);
-- Supports customer first-order cohort calculations.
CREATE INDEX ix_sales_customer ON fact_sales(customer_key, order_date_key, order_id);
-- Supports return reconciliation by sale line.
CREATE INDEX ix_returns_sale ON fact_returns(sale_key);
-- Supports regional shipping winsorization audit queries.
CREATE INDEX ix_orders_geo_date ON dim_geography(region, state);
