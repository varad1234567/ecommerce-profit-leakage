"""Independent pandas-based reconciliation, view exports, event checks, and gate status."""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "data" / "warehouse.db"
LOGS = ROOT / "logs"
VIEWS = ("vw_monthly_margin_waterfall", "vw_margin_killing_skus", "vw_discount_band_impact",
         "vw_regional_profitability", "vw_sales_enriched")
FINANCIALS = ("gross_sales", "discount_amount", "cogs", "shipping_cost", "refund_amount", "net_profit")


def main() -> int:
    summary = json.loads((LOGS / "data_quality_summary.json").read_text(encoding="utf-8"))
    conn = sqlite3.connect(DB)
    failures, checks = [], {}
    # 1. Raw-table row accounting.
    accounting_deltas = {t: v["delta"] for t, v in summary["row_accounting"].items()}
    checks["row_accounting_deltas"] = accounting_deltas
    if any(accounting_deltas.values()): failures.append(f"row accounting deltas: {accounting_deltas}")

    # 2. Independent recomputation from a cleaned pandas DataFrame.
    clean = pd.read_csv(ROOT / "data" / "cleaned_sales.csv")
    clean["recomputed_net_profit"] = (clean["gross_sales"] - clean["discount_amount"] - clean["cogs"]
                                      - clean["shipping_cost"] - clean["refund_amount"])
    recomputed = int(clean["recomputed_net_profit"].sum())
    persisted = int(conn.execute("SELECT COALESCE(SUM(net_profit),0) FROM fact_sales").fetchone()[0])
    checks["independent_net_profit"] = {"pandas_cents": recomputed, "database_cents": persisted, "delta_cents": recomputed-persisted}
    if recomputed != persisted: failures.append(f"independent net profit delta {recomputed-persisted} cents")

    fact = {name: int(conn.execute(f"SELECT COALESCE(SUM({name}),0) FROM fact_sales").fetchone()[0]) for name in FINANCIALS}
    view_checks = {}
    for view in VIEWS:
        frame = pd.read_sql_query(f"SELECT * FROM {view}", conn)
        if frame.empty: failures.append(f"view returned no rows: {view}")
        missing = [x for x in FINANCIALS if x not in frame.columns]
        if missing:
            failures.append(f"view missing financial columns {view}: {missing}"); continue
        totals = {x: int(frame[x].fillna(0).sum()) for x in FINANCIALS}
        deltas = {x: totals[x]-fact[x] for x in FINANCIALS}
        view_checks[view] = {"rows": int(len(frame)), "totals_cents": totals, "deltas_cents": deltas}
        if any(deltas.values()): failures.append(f"view reconciliation {view}: {deltas}")
        export_dir = ROOT / "exports" / "powerbi"
        export_dir.mkdir(parents=True, exist_ok=True)
        frame.to_csv(export_dir / f"{view}.csv", index=False, encoding="utf-8")
    checks["fact_totals_cents"] = fact
    checks["views"] = view_checks

    # 4a. Shipping allocation reconciles to each winsorized order, excluding orders with no loaded lines.
    expected = pd.read_csv(ROOT / "data" / "cleaned_orders.csv")
    actual = pd.read_sql_query("SELECT order_id,SUM(shipping_cost) AS allocated FROM fact_sales GROUP BY order_id", conn)
    merged = expected[expected["has_loaded_lines"] == 1].merge(actual, on="order_id", how="left")
    ship_delta = merged["allocated"].fillna(0).astype("int64") - merged["winsorized_shipping_cents"].astype("int64")
    no_line = int((expected["has_loaded_lines"] == 0).sum())
    checks["shipping_allocation"] = {"orders_checked": int(len(merged)), "zero_valid_line_orders_excluded": no_line,
                                     "max_abs_delta_cents": int(ship_delta.abs().max()) if len(ship_delta) else 0,
                                     "total_delta_cents": int(ship_delta.sum())}
    if len(ship_delta) and (ship_delta != 0).any(): failures.append("shipping allocation does not equal winsorized fee for every loaded order")

    # 4b. Stored line refund equals child-return refunds, per line and globally.
    refund_rows = conn.execute("""SELECT f.sale_key,f.refund_amount,COALESCE(SUM(r.refund_amount),0) AS child_refund
      FROM fact_sales f LEFT JOIN fact_returns r ON r.sale_key=f.sale_key GROUP BY f.sale_key,f.refund_amount""").fetchall()
    refund_deltas = [int(child)-int(parent) for _, parent, child in refund_rows]
    checks["refund_reconciliation"] = {"lines_checked": len(refund_rows), "nonzero_line_deltas": sum(1 for x in refund_deltas if x),
                                       "global_delta_cents": sum(refund_deltas)}
    if any(refund_deltas): failures.append("refund child rows do not sum to line refund")

    # Survival and negative-SKU post-ETL assertions from the pipeline audit.
    checks["planted_events"] = summary["planted_events"]
    checks["negative_profit_sku_count"] = summary["negative_profit_sku_count"]
    if not all(x["survived"] for x in summary["planted_events"]): failures.append("one or more planted events did not survive")
    if summary["negative_profit_sku_count"] < 25: failures.append("fewer than 25 negative-profit SKUs")
    checks["detected_vs_injected"] = {"detected": summary["detected_anomalies"], "injected": summary["injected_anomalies"],
                                      "notes": summary["detection_notes"]}
    checks["failures"] = failures
    checks["passed"] = not failures
    (LOGS / "reconciliation.json").write_text(json.dumps(checks, indent=2), encoding="utf-8")
    conn.close()
    print(json.dumps({"passed": checks["passed"], "row_accounting_deltas": accounting_deltas,
                      "pandas_net_profit_delta_cents": recomputed-persisted,
                      "view_rows": {k: v["rows"] for k,v in view_checks.items()},
                      "view_deltas_cents": {k: v["deltas_cents"] for k,v in view_checks.items()},
                      "shipping": checks["shipping_allocation"], "refunds": checks["refund_reconciliation"],
                      "events_survived": sum(x["survived"] for x in summary["planted_events"]),
                      "negative_profit_skus": summary["negative_profit_sku_count"], "failures": failures}, indent=2))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
