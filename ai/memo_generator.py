"""Dashboard-aligned fact builder and numerically grounded CFO memo writer."""
from __future__ import annotations

import csv
from datetime import date, datetime, timezone
import html
import json
import logging
from pathlib import Path
import re
from typing import Any
import uuid

import pandas as pd

from backend.db import close_read_only, connect_read_only, current_engine, select_rows
from .grounding import verify_numbers
from .llm_client import LLMClient, LLMResult, OfflineClient, create_llm_client
from .simulator import simulate_margin_recovery

LOGGER = logging.getLogger(__name__)


def _validate_filters(filters: dict | None) -> dict:
    filters = dict(filters or {})
    allowed = {"start_date", "end_date", "region", "category", "customer_segment"}
    unknown = sorted(set(filters) - allowed)
    if unknown:
        raise ValueError(f"unsupported filters: {unknown}")
    for key in ("start_date", "end_date"):
        if filters.get(key):
            try: date.fromisoformat(str(filters[key]))
            except ValueError as exc: raise ValueError(f"{key} must be YYYY-MM-DD") from exc
    if filters.get("start_date") and filters.get("end_date") and filters["start_date"] > filters["end_date"]:
        raise ValueError("start_date must be on or before end_date")
    return {k: v for k, v in filters.items() if v is not None and v != ""}


def _where(filters: dict, engine: str, prefix: str = "") -> tuple[str, list]:
    clauses, params = [], []
    for key, column in (("start_date", "order_date"), ("end_date", "order_date"),
                        ("region", "region"), ("category", "category"), ("customer_segment", "customer_segment")):
        if key not in filters: continue
        op = ">=" if key == "start_date" else "<=" if key == "end_date" else "="
        clauses.append(f"{prefix}{column} {op} {'?' if engine == 'sqlite' else '%s'}")
        params.append(filters[key])
    if not clauses: return "", params
    return " WHERE " + " AND ".join(clauses), params


def _money(cents: int | float) -> float:
    return round(float(cents) / 100.0, 2)


def _money_display(dollars: float) -> str:
    return f"-${abs(dollars):,.2f}" if dollars < 0 else f"${dollars:,.2f}"


def _fact(key: str, raw_value: Any, unit: str, display: str) -> dict:
    return {"key": key, "raw_value": raw_value, "unit": unit, "display": str(display)}


def _numeric_fact(key: str, raw_value: float | int, unit: str) -> dict:
    value = float(raw_value) if unit in {"dollars", "percent", "ratio", "score"} else int(raw_value)
    if unit == "dollars": display = _money_display(value)
    elif unit == "percent": display = f"{value:.1f}%"
    elif unit == "count": display = f"{value:,} orders"
    elif unit == "ratio": display = f"{value:.3f}"
    elif unit == "score": display = f"{value:.4f}"
    else: display = str(raw_value)
    return _fact(key, value, unit, display)


def _text_fact(key: str, value: str) -> dict:
    return _fact(key, str(value), "text", str(value))


def _all_fact_items(value: Any) -> list[dict]:
    result: list[dict] = []
    if isinstance(value, dict):
        if {"key", "raw_value", "unit", "display"}.issubset(value):
            result.append(value)
        else:
            for child in value.values(): result.extend(_all_fact_items(child))
    elif isinstance(value, list):
        for child in value: result.extend(_all_fact_items(child))
    return result


def _display_only(value: Any):
    """Strip numeric raw values before giving memo facts to a language model."""
    if isinstance(value, dict):
        if {"key", "raw_value", "unit", "display"}.issubset(value):
            return {"key": value["key"], "display": value["display"]}
        return {key: _display_only(child) for key, child in value.items() if key not in {"fact_items", "simulation_raw"}}
    if isinstance(value, list): return [_display_only(child) for child in value]
    return value


def build_facts(filters: dict | None = None, db_path: str | Path | None = None, engine: str | None = None) -> dict:
    filters = _validate_filters(filters)
    engine = (engine or current_engine()).casefold()
    connection, db_session = connect_read_only(engine, db_path) if db_path else connect_read_only(engine)
    try:
        where, params = _where(filters, engine)
        _, total_rows = select_rows(connection, engine,
            "SELECT COUNT(*) AS line_count, COUNT(DISTINCT order_id) AS order_count, "
            "SUM(gross_sales) AS gross_sales, SUM(discount_amount) AS discount_amount, SUM(cogs) AS cogs, "
            "SUM(shipping_cost) AS shipping_cost, SUM(refund_amount) AS refund_amount, SUM(net_profit) AS net_profit "
            "FROM vw_sales_enriched" + where, params)
        totals = total_rows[0]
        if not totals or int(totals["line_count"] or 0) == 0:
            return {"status": "no_data", "filters": filters, "db_engine": engine, "db_session": db_session,
                    "items": [], "tables": {}, "note": "No rows matched the selected filters."}

        _, monthly = select_rows(connection, engine,
            "SELECT year_month, SUM(net_profit) AS net_profit FROM vw_sales_enriched" + where +
            " GROUP BY year_month ORDER BY year_month", params)
        best_month = max(monthly, key=lambda row: row["net_profit"])
        worst_month = min(monthly, key=lambda row: row["net_profit"])
        _, skus = select_rows(connection, engine,
            "SELECT sku, product_name, category, SUM(gross_sales) AS gross_sales, "
            "SUM(discount_amount) AS discount_amount, SUM(net_profit) AS net_profit "
            "FROM vw_sales_enriched" + where + " GROUP BY sku, product_name, category HAVING SUM(net_profit) < 0 ORDER BY net_profit ASC LIMIT 5", params)
        _, band_rows = select_rows(connection, engine,
            "SELECT CASE WHEN discount_amount=0 THEN '0%' WHEN discount_amount*10<=gross_sales THEN '1-10%' "
            "WHEN discount_amount*5<=gross_sales THEN '11-20%' ELSE '21%+' END AS discount_band, "
            "COUNT(*) AS line_count, COUNT(DISTINCT order_id) AS order_count, SUM(gross_sales) AS gross_sales, "
            "SUM(discount_amount) AS discount_amount, SUM(net_profit) AS net_profit "
            "FROM vw_sales_enriched" + where + " GROUP BY discount_band", params)
        band_order = {"0%": 0, "1-10%": 1, "11-20%": 2, "21%+": 3}
        band_rows.sort(key=lambda row: band_order.get(row["discount_band"], 9))
        _, regions = select_rows(connection, engine,
            "SELECT region, SUM(gross_sales) AS gross_sales, SUM(discount_amount) AS discount_amount, "
            "SUM(shipping_cost) AS shipping_cost, SUM(net_profit) AS net_profit FROM vw_sales_enriched" + where +
            " GROUP BY region", params)
        for row in regions:
            denom = row["gross_sales"] - row["discount_amount"]
            row["shipping_to_revenue_ratio"] = row["shipping_cost"] / denom if denom else None
        regions = sorted(regions, key=lambda row: (row["shipping_to_revenue_ratio"] is None,
                                                   -(row["shipping_to_revenue_ratio"] or 0)))[:3]

        min_date = filters.get("start_date") or "0001-01-01"
        max_date = filters.get("end_date") or "9999-12-31"
        placeholder = "?" if engine == "sqlite" else "%s"
        anomaly_sql = f"SELECT sku, event_date, primary_region, score, drivers_json FROM ml_anomalies WHERE event_date >= {placeholder} AND event_date <= {placeholder}"
        anomaly_params: list = [min_date, max_date]
        if filters.get("region"):
            anomaly_sql += f" AND primary_region = {placeholder}"
            anomaly_params.append(filters["region"])
        anomaly_sql += " ORDER BY score DESC, event_date DESC LIMIT 5"
        _, anomalies = select_rows(connection, engine, anomaly_sql, anomaly_params)
        for anomaly in anomalies:
            try: anomaly["drivers"] = json.loads(anomaly.pop("drivers_json"))
            except (TypeError, json.JSONDecodeError): anomaly["drivers"] = []
        anomaly_facts = []
        for rank, anomaly in enumerate(anomalies, 1):
            anomaly_facts.append({
                "sku": _text_fact(f"anomaly_sku_{rank}", str(anomaly["sku"])),
                "event_date": _text_fact(f"anomaly_date_{rank}", str(anomaly["event_date"])),
                "primary_region": _text_fact(f"anomaly_region_{rank}", str(anomaly["primary_region"])),
                "score": _numeric_fact(f"anomaly_score_{rank}", float(anomaly["score"]), "score"),
                "drivers": [_text_fact(f"anomaly_driver_{rank}_{i}", str(driver.get("text", "")))
                            for i, driver in enumerate(anomaly["drivers"], 1)],
            })

        _, filtered_lines = select_rows(connection, engine,
            "SELECT order_id, gross_sales, discount_amount, shipping_cost, net_profit FROM vw_sales_enriched" + where,
            params)
        _, order_rows = select_rows(connection, engine,
            "SELECT order_id, SUM(gross_sales) AS gross_sales FROM vw_sales_enriched GROUP BY order_id")
        order_lookup = {str(row["order_id"]): int(row["gross_sales"]) for row in order_rows}
        simulation = simulate_margin_recovery(pd.DataFrame(filtered_lines), order_lookup, cap_pct=15.0)

        line_count = int(totals["line_count"])
        order_count = int(totals["order_count"])
        gross, discount, cogs = int(totals["gross_sales"] or 0), int(totals["discount_amount"] or 0), int(totals["cogs"] or 0)
        shipping, refund, profit = int(totals["shipping_cost"] or 0), int(totals["refund_amount"] or 0), int(totals["net_profit"] or 0)
        net_sales = gross - discount
        items = [
            _fact("line_count", line_count, "count", f"{line_count:,} lines"), _numeric_fact("order_count", order_count, "count"),
            _numeric_fact("gross_sales", _money(gross), "dollars"), _numeric_fact("discount_amount", _money(discount), "dollars"),
            _numeric_fact("net_sales", _money(net_sales), "dollars"), _numeric_fact("cogs", _money(cogs), "dollars"),
            _numeric_fact("shipping_cost", _money(shipping), "dollars"), _numeric_fact("refund_amount", _money(refund), "dollars"),
            _numeric_fact("net_profit", _money(profit), "dollars"),
            _numeric_fact("net_margin_pct", 100.0 * profit / net_sales if net_sales else 0.0, "percent"),
            _numeric_fact("discount_share_of_gross_pct", 100.0 * discount / gross if gross else 0.0, "percent"),
            _numeric_fact("shipping_share_of_net_sales_pct", 100.0 * shipping / net_sales if net_sales else 0.0, "percent"),
            _text_fact("best_month", str(best_month["year_month"])),
            _numeric_fact("best_month_net_profit", _money(best_month["net_profit"]), "dollars"),
            _text_fact("worst_month", str(worst_month["year_month"])),
            _numeric_fact("worst_month_net_profit", _money(worst_month["net_profit"]), "dollars"),
            _numeric_fact("best_worst_month_profit_gap", _money(best_month["net_profit"] - worst_month["net_profit"]), "dollars"),
            _numeric_fact("discount_cap_pct", 15.0, "percent"),
            _numeric_fact("simulator_delta", simulation["delta"], "dollars"),
            _numeric_fact("simulator_projected_net_profit", simulation["projected_net_profit"], "dollars"),
            _numeric_fact("simulator_margin_after_pct", simulation["margin_after_pct"] or 0.0, "percent"),
            _fact("anomaly_count", len(anomalies), "count", f"{len(anomalies):,} anomalies"),
        ]
        tables = {
            "waterfall": [{"metric": item["key"], "fact": item} for item in items if item["key"] in
                          {"gross_sales", "discount_amount", "net_sales", "cogs", "shipping_cost", "refund_amount", "net_profit", "net_margin_pct"}],
            "monthly": [{"month": _text_fact("month", row["year_month"]), "net_profit": _numeric_fact("month_net_profit", _money(row["net_profit"]), "dollars")} for row in monthly],
            "margin_killing_skus": [], "discount_bands": [], "top_shipping_regions": [], "ml_anomalies": anomaly_facts,
        }
        for rank, row in enumerate(skus, 1):
            net_sales_sku = int(row["gross_sales"] or 0) - int(row["discount_amount"] or 0)
            tables["margin_killing_skus"].append({
                "rank": _numeric_fact(f"sku_rank_{rank}", rank, "rank"),
                "sku": _text_fact(f"sku_{rank}", str(row["sku"])), "product_name": _text_fact(f"sku_name_{rank}", str(row["product_name"])),
                "category": _text_fact(f"sku_category_{rank}", str(row["category"])),
                "net_profit": _numeric_fact(f"sku_net_profit_{rank}", _money(row["net_profit"]), "dollars"),
                "net_margin_pct": _numeric_fact(f"sku_margin_{rank}", 100 * row["net_profit"] / net_sales_sku if net_sales_sku else 0, "percent"),
                "gap_from_worst_sku": _numeric_fact(f"sku_gap_{rank}", _money(row["net_profit"] - skus[0]["net_profit"]), "dollars"),
            })
        for row in band_rows:
            band_display = {"0%": "no discount", "1-10%": "1 to 10 percent", "11-20%": "11 to 20 percent",
                            "21%+": "over 20 percent"}.get(str(row["discount_band"]), str(row["discount_band"]))
            tables["discount_bands"].append({
                "discount_band": _fact("discount_band", str(row["discount_band"]), "text", band_display),
                "order_count": _numeric_fact("discount_band_order_count", int(row["order_count"]), "count"),
                "gross_sales": _numeric_fact("discount_band_gross_sales", _money(row["gross_sales"]), "dollars"),
                "discount_amount": _numeric_fact("discount_band_discount", _money(row["discount_amount"]), "dollars"),
                "net_profit": _numeric_fact("discount_band_net_profit", _money(row["net_profit"]), "dollars"),
                "net_margin_pct": _numeric_fact("discount_band_net_margin", 100 * row["net_profit"] / (row["gross_sales"] - row["discount_amount"]) if row["gross_sales"] != row["discount_amount"] else 0.0, "percent"),
            })
        for row in regions:
            ratio_pct = 100.0 * row["shipping_to_revenue_ratio"] if row["shipping_to_revenue_ratio"] is not None else 0.0
            tables["top_shipping_regions"].append({
                "region": _text_fact("region", str(row["region"])),
                "shipping_to_revenue_ratio": _numeric_fact("region_shipping_ratio", ratio_pct, "percent"),
                "shipping_cost": _numeric_fact("region_shipping_cost", _money(row["shipping_cost"]), "dollars"),
                "net_profit": _numeric_fact("region_net_profit", _money(row["net_profit"]), "dollars"),
            })
        facts = {"filters": filters, "items": items, "waterfall": tables["waterfall"],
                 "monthly": tables["monthly"], "best_month": {"month": items[12], "net_profit": items[13]},
                 "worst_month": {"month": items[14], "net_profit": items[15]},
                 "margin_killing_skus": tables["margin_killing_skus"], "discount_bands": tables["discount_bands"],
                 "top_shipping_regions": tables["top_shipping_regions"], "ml_anomalies": anomalies,
                 "simulator": {"discount_cap_pct": items[17], "delta": items[18],
                               "projected_net_profit": items[19], "margin_after_pct": items[20],
                               "baseline_net_profit": _numeric_fact("simulator_baseline_net_profit", simulation["baseline_net_profit"], "dollars"),
                               "margin_before_pct": _numeric_fact("simulator_margin_before_pct", simulation["margin_before_pct"] or 0.0, "percent"),
                               "margin_delta_pp": _numeric_fact("simulator_margin_delta_pp", simulation["margin_delta_pp"] or 0.0, "percent"),
                               "discount_recovery_ratio": _numeric_fact("simulator_discount_recovery_ratio", (simulation["recovery_pct_of_discount_spend"] or 0.0) * 100.0, "percent"),
                               "shipping_recovery_rate": _numeric_fact("simulator_shipping_recovery_rate", simulation["shipping_recovery_rate"] * 100.0, "percent"),
                               "orders_affected": _numeric_fact("simulator_orders_affected", simulation["orders_affected"], "count"),
                               "lines_affected": _fact("simulator_lines_affected", int(simulation["lines_affected"]), "count", f"{int(simulation['lines_affected']):,} lines"),
                               "demand_unchanged_upper_bound": _text_fact("demand_unchanged_upper_bound", str(simulation["demand_unchanged_upper_bound"]).lower()),
                               "assumptions": simulation["assumptions"]},
                 "anomaly_note": "No anomalies matched the date and active region filters." if not anomalies else None,
                 "anomaly_filter_note": "ml_anomalies are SKU/day/primary_region-grain; they are filtered by date and primary_region, not by category or customer segment." +
                    (" The active category filter does not filter anomaly rows." if filters.get("category") else ""),
                 "rank_gap_fact": items[16],
                 "units_note": "Currency raw_value entries are dollars, not cents; SQL financial inputs remain integer cents."}
        # All numerical facts are also directly enumerable for callers and the verifier.
        facts["fact_items"] = _all_fact_items(facts)
        return {"status": "ok", "filters": filters, "db_engine": engine, "db_session": db_session, **facts}
    finally:
        close_read_only(connection, engine)


def _offline_memo(facts: dict) -> str:
    items = {item["key"]: item for item in facts["items"]}
    worst_sku = facts["margin_killing_skus"][0] if facts["margin_killing_skus"] else None
    weakest_band = min(facts["discount_bands"], key=lambda row: row["net_profit"]["raw_value"]) if facts["discount_bands"] else None
    top_region = facts["top_shipping_regions"][0] if facts["top_shipping_regions"] else None
    lines = [
        "## Executive Summary",
        f"The filtered view covers {items['order_count']['display']} and records net profit of {items['net_profit']['display']} at a net margin of {items['net_margin_pct']['display']}. "
        f"The strongest month was {items['best_month']['display']} with net profit of {items['best_month_net_profit']['display']}; "
        f"the weakest was {items['worst_month']['display']} with net profit of {items['worst_month_net_profit']['display']}.",
        "",
        "## Top 3 Root Causes",
        f"- The lowest-ranked SKU in this filtered slice is {worst_sku['product_name']['display']} ({worst_sku['sku']['display']}), with net profit of {worst_sku['net_profit']['display']}." if worst_sku else "- No SKU rows are available.",
        f"- Discount band {weakest_band['discount_band']['display']} has net profit of {weakest_band['net_profit']['display']}." if weakest_band else "- No discount-band rows are available.",
        f"- {top_region['region']['display']} has the highest shipping-to-revenue ratio among the displayed regions: {top_region['shipping_to_revenue_ratio']['display']}." if top_region else "- No regional rows are available.",
        "",
        "## Prioritized Recovery Actions",
        f"- Use the {items['discount_cap_pct']['display']} discount-cap scenario as an upper-bound review; the simulator estimates a net-profit change of {items['simulator_delta']['display']}, with projected net profit of {items['simulator_projected_net_profit']['display'] }.",
        "- Review the margin drivers for the lowest-ranked SKU before changing price or assortment.",
        "- Review shipping allocation and fulfillment costs for the region with the highest shipping-to-revenue ratio.",
    ]
    return "\n".join(lines)


def _safe_markdown_html(markdown: str) -> str:
    chunks = []
    in_list = False
    for line in markdown.splitlines():
        escaped = html.escape(line, quote=True)
        if line.startswith("## "):
            if in_list: chunks.append("</ul>"); in_list = False
            chunks.append(f"<h2>{html.escape(line[3:], quote=True)}</h2>")
        elif line.startswith("- "):
            if not in_list: chunks.append("<ul>"); in_list = True
            chunks.append(f"<li>{escaped[2:]}</li>")
        elif line.strip():
            if in_list: chunks.append("</ul>"); in_list = False
            chunks.append(f"<p>{escaped}</p>")
        elif in_list:
            chunks.append("</ul>"); in_list = False
    if in_list: chunks.append("</ul>")
    return "\n".join(chunks)


def generate_memo(filters: dict | None = None, llm_client: LLMClient | None = None,
                  db_path: str | Path | None = None, engine: str | None = None) -> dict:
    facts_result = build_facts(filters, db_path=db_path, engine=engine)
    generated_at = datetime.now(timezone.utc).isoformat()
    mode = "offline_template"
    fallback_reason = "GEMINI_API_KEY is not configured; used offline template."
    if facts_result["status"] == "no_data":
        return {"status": "no_data", "memo_markdown": "", "memo_html": "", "facts": facts_result,
                "grounding": {"grounding_score": None, "flag": "no_figures_cited", "verified": [], "unverified": []},
                "mode": mode, "db_engine": facts_result["db_engine"], "generated_at": generated_at,
                "filters": facts_result["filters"], "fallback_reason": fallback_reason}
    client = llm_client or create_llm_client()
    system = ("Write a CFO-ready memo with exactly these sections: Executive Summary, Top 3 Root Causes, Prioritized Recovery Actions. "
              "Use only the provided facts and cite only their display strings. Do not calculate, infer new numbers, or invent claims.")
    user = "Facts (JSON contains display strings only for fact values; cite only those strings):\n" + json.dumps(_display_only(facts_result), ensure_ascii=False, default=str)
    if isinstance(client, OfflineClient):
        memo = _offline_memo(facts_result)
        fallback_reason = client.fallback_reason or fallback_reason
    else:
        result: LLMResult = client.generate(system, user)
        mode, fallback_reason = result.mode, result.fallback_reason
        memo = _offline_memo(facts_result) if result.mode == "offline_template" else result.text
    grounding = verify_numbers(memo, facts_result)
    if mode == "offline_template" and grounding["grounding_score"] != 1.0:
        raise RuntimeError(f"offline memo did not fully ground its numbers: {grounding['unverified']}")
    return {"status": "ok", "memo_markdown": memo, "memo_html": _safe_markdown_html(memo), "facts": facts_result,
            "grounding": grounding, "mode": mode, "db_engine": facts_result["db_engine"],
            "generated_at": generated_at, "filters": facts_result["filters"], "fallback_reason": fallback_reason}


def export_memo(result: dict, output_dir: str | Path) -> dict[str, str]:
    directory = Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    markdown_path = directory / "margin_recovery_memo.md"
    html_path = directory / "margin_recovery_memo.html"
    csv_path = directory / "margin_recovery_facts.csv"
    markdown_path.write_text(result.get("memo_markdown", ""), encoding="utf-8")
    html_path.write_text(result.get("memo_html", ""), encoding="utf-8")
    items = result.get("facts", {}).get("fact_items", [])
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["key", "raw_value", "unit", "display"])
        writer.writeheader()
        writer.writerows({key: item.get(key) for key in writer.fieldnames} for item in items)
    return {"csv": str(csv_path), "markdown": str(markdown_path), "html": str(html_path)}
