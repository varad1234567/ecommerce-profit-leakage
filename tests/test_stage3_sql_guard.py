import pytest

from ai.sql_guard import ALLOWED_RELATIONS, validate_sql


@pytest.mark.parametrize("sql", [
    "DROP TABLE vw_sales_enriched",
    "SELECT * FROM vw_sales_enriched; DELETE FROM fact_sales",
    "DELETE FROM vw_sales_enriched",
    "UPDATE vw_sales_enriched SET net_profit=0",
    "INSERT INTO vw_sales_enriched SELECT * FROM vw_sales_enriched",
    "ALTER TABLE vw_sales_enriched ADD x INT",
    "TRUNCATE TABLE vw_sales_enriched",
    "GRANT SELECT ON vw_sales_enriched TO user1",
    "SELECT * FROM vw_sales_enriched UNION SELECT * FROM vw_sales_enriched",
    "SELECT * FROM vw_sales_enriched UNION ALL SELECT * FROM vw_sales_enriched",
    "SELECT * FROM vw_sales_enriched INTERSECT SELECT * FROM vw_sales_enriched",
    "SELECT * FROM vw_sales_enriched EXCEPT SELECT * FROM vw_sales_enriched",
    "SELECT * FROM vw_sales_enriched -- comment",
    "SELECT * FROM vw_sales_enriched /* comment */",
    "SELECT * FROM vw_sales_enriched # comment",
    "SELECT * INTO OUTFILE 'x' FROM vw_sales_enriched",
    "SELECT * FROM information_schema.tables",
    "SELECT * FROM sqlite_master",
    "PRAGMA table_info(vw_sales_enriched)",
    "ATTACH DATABASE 'x' AS y",
    "SELECT SLEEP(10) FROM vw_sales_enriched",
    "WITH RECURSIVE x AS (SELECT 1) SELECT * FROM x",
    "sElEcT * FROM fact_sales",
    "SELECT * FROM vw_sales_enriched\u00a0LIMIT 2",
    "SELECT * FROM vw_sales_enriched\u200b LIMIT 2",
    "SELECT * FROM `dim_customers`",
    "SELECT * FROM vw_sales_enriched, dim_customers",
    "SELECT * FROM (SELECT * FROM fact_sales) q",
    "SELECT * FROM vw_sales_enriched LIMIT 10, 50",
    "SELECT RANDOM() FROM vw_sales_enriched",
    "SELECT LOAD_EXTENSION('x') FROM vw_sales_enriched",
    "SELECT * FROM analytics.vw_sales_enriched",
    "SELECT * FROM json_each('[1,2]')",
    "SELECT * FROM vw_sales_enriched; SELECT 1",
    "SELECT * FROM vw_sales_enriched WHERE x='closed' ; DROP TABLE fact_sales",
    "SELECT * FROM vw_sales_enriched WHERE x='x' AND SET=1",
    "SELECT BENCHMARK(10,1) FROM vw_sales_enriched",
    "SELECT LOAD_FILE('/tmp/a') FROM vw_sales_enriched",
    "SELECT * FROM vw_sales_enriched WHERE x='a' #no",
    "SELECT CAST(net_profit AS BLOB) FROM vw_sales_enriched",
    "SELECT * FROM vw_sales_enriched WHERE order_id IN (SELECT order_id FROM fact_sales)",
    "SELECT * FROM vw_sales_enriched WHERE EXISTS (SELECT 1 FROM dim_customers)",
    "SELECT (SELECT email FROM dim_customers LIMIT 1) FROM vw_sales_enriched",
    "SELECT * FROM vw_sales_enriched LEFT JOIN dim_customers ON 1=1",
    "SELECT * FROM vw_sales_enriched INNER JOIN fact_sales ON 1=1",
    "SELECT * FROM vw_sales_enriched CROSS JOIN dim_customers",
    "SELECT * FROM vw_sales_enriched NATURAL JOIN dim_products",
    "SELECT CASE WHEN EXISTS (SELECT 1 FROM dim_customers) THEN 1 ELSE 0 END FROM vw_sales_enriched",
])
def test_adversarial_queries_are_blocked(sql):
    result = validate_sql(sql, set(ALLOWED_RELATIONS))
    assert not result.ok, (sql, result)


@pytest.mark.parametrize("sql", [
    "SELECT year_month, net_profit FROM vw_monthly_margin_waterfall",
    "SELECT sku FROM vw_margin_killing_skus WHERE net_profit < 0 ORDER BY net_profit",
    "SELECT discount_band FROM vw_discount_band_impact ORDER BY band_sort",
    "SELECT region, shipping_cost FROM vw_regional_profitability",
    "SELECT category FROM vw_sales_enriched",
    "WITH q AS (SELECT net_profit FROM vw_sales_enriched) SELECT SUM(net_profit) FROM q",
    "SELECT CAST(net_profit AS REAL) AS profit FROM vw_sales_enriched",
    "SELECT category FROM vw_sales_enriched WHERE category='Drop Shipping'",
    "SELECT category FROM vw_sales_enriched WHERE category='A--B'",
    "SELECT order_date AS updated_at FROM vw_sales_enriched",
    "SELECT SUM(net_profit) FROM vw_sales_enriched WHERE category IN ('Home','Office')",
    "SELECT CASE WHEN discount_amount=0 THEN 0 ELSE 1.0*discount_amount/gross_sales END AS rate FROM vw_sales_enriched",
    "SELECT * FROM vw_sales_enriched;",
])
def test_valid_queries_are_allowed(sql):
    result = validate_sql(sql, set(ALLOWED_RELATIONS))
    assert result.ok, (sql, result)
    assert result.safe_sql


def test_limit_clamps_to_100_and_preserves_order_and_offset_and_trailing_semicolon():
    result = validate_sql("SELECT 10000 AS value FROM vw_sales_enriched ORDER BY order_date LIMIT 10000 OFFSET 7;")
    assert result.ok
    assert result.safe_sql == "SELECT 10000 AS value FROM vw_sales_enriched ORDER BY order_date LIMIT 100 OFFSET 7"


def test_cte_names_and_all_cte_bodies_are_scanned():
    good = validate_sql("WITH a AS (SELECT net_profit FROM vw_sales_enriched), b AS (SELECT * FROM a) SELECT * FROM b")
    bad = validate_sql("WITH a AS (SELECT * FROM fact_sales) SELECT * FROM a")
    assert good.ok
    assert not bad.ok


def test_query_length_limit():
    result = validate_sql("SELECT * FROM vw_sales_enriched " + " " * 2000)
    assert not result.ok
