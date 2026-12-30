DROP VIEW IF EXISTS vw_monthly_margin_waterfall;
CREATE VIEW vw_monthly_margin_waterfall AS
WITH m AS (
  SELECT d.year_month, SUM(f.gross_sales) AS gross_sales, SUM(f.discount_amount) AS discount_amount,
         SUM(f.refund_amount) AS refund_amount, SUM(f.cogs) AS cogs,
         SUM(f.shipping_cost) AS shipping_cost, SUM(f.net_profit) AS net_profit
  FROM fact_sales f JOIN dim_date d ON d.date_key=f.order_date_key
  GROUP BY d.year_month
)
SELECT year_month, gross_sales, discount_amount, refund_amount, cogs, shipping_cost, net_profit,
       1.0 * net_profit / NULLIF(gross_sales-discount_amount,0) AS net_margin_pct,
       net_profit-LAG(net_profit) OVER (ORDER BY year_month) AS mom_net_profit_change
FROM m;

DROP VIEW IF EXISTS vw_margin_killing_skus;
CREATE VIEW vw_margin_killing_skus AS
WITH sku_totals AS (
  SELECT p.sku, p.product_name, p.category, SUM(f.quantity) AS units_sold,
         SUM(f.gross_sales) AS gross_sales, SUM(f.discount_amount) AS discount_amount,
         SUM(f.cogs) AS cogs, SUM(f.shipping_cost) AS shipping_cost,
         SUM(f.refund_amount) AS refund_amount, SUM(f.returned_qty) AS returned_qty,
         SUM(f.net_profit) AS net_profit
  FROM dim_products p LEFT JOIN fact_sales f ON f.product_key=p.product_key
  GROUP BY p.sku, p.product_name, p.category
), losses AS (
  SELECT sku, RANK() OVER (ORDER BY net_profit ASC) AS loss_rank
  FROM sku_totals WHERE net_profit < 0
)
SELECT s.sku, s.product_name, s.category, s.units_sold, s.gross_sales, s.discount_amount, s.cogs,
       s.shipping_cost, s.refund_amount, s.net_profit,
       s.discount_amount+s.refund_amount+s.shipping_cost AS total_erosion,
       1.0*s.returned_qty/NULLIF(s.units_sold,0) AS return_rate,
       1.0*s.discount_amount/NULLIF(s.gross_sales,0) AS avg_discount_pct, l.loss_rank
FROM sku_totals s LEFT JOIN losses l ON l.sku=s.sku;

DROP VIEW IF EXISTS vw_discount_band_impact;
CREATE VIEW vw_discount_band_impact AS
WITH banded AS (
  SELECT f.*, CASE WHEN f.discount_amount=0 THEN '0%'
                   WHEN f.discount_amount*10<=f.gross_sales THEN '1-10%'
                   WHEN f.discount_amount*5<=f.gross_sales THEN '11-20%'
                   ELSE '21%+' END AS discount_band,
         CASE WHEN f.discount_amount=0 THEN 0 WHEN f.discount_amount*10<=f.gross_sales THEN 1
              WHEN f.discount_amount*5<=f.gross_sales THEN 2 ELSE 3 END AS band_sort
  FROM fact_sales f
)
SELECT discount_band, band_sort, COUNT(DISTINCT order_id) AS distinct_orders, COUNT(*) AS line_count,
       SUM(gross_sales) AS gross_sales, SUM(discount_amount) AS discount_amount, SUM(cogs) AS cogs,
       SUM(shipping_cost) AS shipping_cost, SUM(refund_amount) AS refund_amount, SUM(net_profit) AS net_profit,
       1.0*SUM(net_profit)/NULLIF(SUM(gross_sales)-SUM(discount_amount),0) AS net_margin_pct
FROM banded GROUP BY discount_band, band_sort;

DROP VIEW IF EXISTS vw_regional_profitability;
CREATE VIEW vw_regional_profitability AS
SELECT g.region, g.state, SUM(f.gross_sales) AS gross_sales, SUM(f.discount_amount) AS discount_amount,
       SUM(f.cogs) AS cogs, SUM(f.shipping_cost) AS shipping_cost, SUM(f.refund_amount) AS refund_amount,
       1.0*SUM(f.shipping_cost)/NULLIF(SUM(f.gross_sales)-SUM(f.discount_amount),0) AS shipping_to_revenue_ratio,
       1.0*SUM(f.net_profit)/NULLIF(SUM(f.gross_sales)-SUM(f.discount_amount),0) AS net_margin_pct,
       SUM(f.net_profit) AS net_profit
FROM fact_sales f JOIN dim_geography g ON g.geography_key=f.geography_key
GROUP BY g.region, g.state;

DROP VIEW IF EXISTS vw_sales_enriched;
CREATE VIEW vw_sales_enriched AS
SELECT f.order_id, d.full_date AS order_date, d.year, d.month, d.year_month, d.quarter, d.is_weekend,
       g.region, g.state, p.category, p.sku, p.product_name, c.customer_segment, f.is_first_order,
       f.quantity, f.unit_price, f.returned_qty, f.restocked_qty, f.gross_sales, f.discount_amount,
       f.cogs, f.shipping_cost, f.refund_amount, f.net_profit
FROM fact_sales f JOIN dim_date d ON d.date_key=f.order_date_key
JOIN dim_geography g ON g.geography_key=f.geography_key
JOIN dim_products p ON p.product_key=f.product_key
JOIN dim_customers c ON c.customer_key=f.customer_key;
