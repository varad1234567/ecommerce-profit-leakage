import json
import sqlite3
from pathlib import Path

from etl import generate_data, pipeline, reconcile

ROOT = Path(__file__).resolve().parents[1]


def snapshot():
    con = sqlite3.connect(ROOT / "data" / "warehouse.db")
    tables = ["dim_date", "dim_geography", "dim_customers", "dim_products", "fact_sales", "fact_returns", "etl_rejects", "ml_anomalies"]
    counts = {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in tables}
    keys = {
        "dates": con.execute("SELECT date_key,full_date FROM dim_date ORDER BY date_key").fetchall(),
        "geography": con.execute("SELECT geography_key,region,state FROM dim_geography ORDER BY geography_key").fetchall(),
        "customers": con.execute("SELECT customer_key,customer_id FROM dim_customers ORDER BY customer_key").fetchall(),
        "products": con.execute("SELECT product_key,product_id,sku FROM dim_products ORDER BY product_key").fetchall(),
        "sales": con.execute("SELECT sale_key,order_id,line_number FROM fact_sales ORDER BY sale_key").fetchall(),
        "returns": con.execute("SELECT return_key,return_id,sale_key FROM fact_returns ORDER BY return_key").fetchall(),
        "rejects": con.execute("SELECT reject_key,source_table,source_row_id FROM etl_rejects ORDER BY reject_key").fetchall(),
    }
    totals = con.execute("SELECT SUM(gross_sales),SUM(discount_amount),SUM(cogs),SUM(shipping_cost),SUM(refund_amount),SUM(net_profit) FROM fact_sales").fetchone()
    con.close()
    return counts, keys, totals


def test_seeded_pipeline_is_idempotent_and_reconciles():
    generate_data.main()
    pipeline.main()
    first = snapshot()
    pipeline.main()
    second = snapshot()
    assert first == second
    assert reconcile.main() == 0
    report = json.loads((ROOT / "logs" / "reconciliation.json").read_text(encoding="utf-8"))
    assert report["passed"]
    assert all(all(delta == 0 for delta in view["deltas_cents"].values()) for view in report["views"].values())
    assert report["negative_profit_sku_count"] >= 25
    assert all(event["survived"] for event in report["planted_events"])


def test_sales_view_has_no_customer_pii():
    con = sqlite3.connect(ROOT / "data" / "warehouse.db")
    columns = {x[1] for x in con.execute("PRAGMA table_info(vw_sales_enriched)")}
    con.close()
    assert not columns.intersection({"customer_id", "customer_name", "email", "phone", "address"})


def test_margin_rank_and_percentages_are_not_integer_truncated():
    con = sqlite3.connect(ROOT / "data" / "warehouse.db")
    nonzero = con.execute("SELECT COUNT(*) FROM vw_monthly_margin_waterfall WHERE ABS(net_margin_pct)>0.000001").fetchone()[0]
    bad_rank = con.execute("""SELECT COUNT(*) FROM vw_margin_killing_skus
      WHERE (net_profit<0 AND loss_rank IS NULL) OR (net_profit>=0 AND loss_rank IS NOT NULL)""").fetchone()[0]
    con.close()
    assert nonzero > 0
    assert bad_rank == 0
