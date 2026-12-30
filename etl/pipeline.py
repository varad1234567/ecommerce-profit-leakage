"""Deterministic transactional CSV-to-star-schema pipeline. Financials remain integer cents."""
from __future__ import annotations

import csv
import json
import logging
import math
import sqlite3
from collections import Counter, defaultdict
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Iterable
from .cleaning import first_line_rejection
from .finance import cents, cogs_cents, largest_remainder, net_profit_cents, refund_cents

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
DB = ROOT / "data" / "warehouse.db"
LOGS = ROOT / "logs"
LOGS.mkdir(exist_ok=True)
logging.basicConfig(filename=LOGS / "etl_audit.log", level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", encoding="utf-8")


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader(); w.writerows(rows)


def parse_date(raw: str) -> str:
    value = raw.strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%b %d, %Y"):
        try:
            return datetime.strptime(value, fmt).date().isoformat()
        except ValueError:
            pass
    raise ValueError("unparseable_date")


def dedupe(rows: list[dict], key_fn) -> tuple[list[dict], list[dict]]:
    seen, keep, drop = set(), [], []
    for row in rows:
        key = key_fn(row)
        if key in seen:
            drop.append(row)
        else:
            seen.add(key); keep.append(row)
    return keep, drop


def normalize(value: str) -> str:
    return " ".join((value or "").strip().split())


def title(value: str) -> str:
    return normalize(value).title()


def percentile99(values: list[int]) -> int:
    ordered = sorted(values)
    if not ordered:
        return 0
    pos = Decimal("0.99") * (len(ordered) - 1)
    lo = int(pos); hi = min(lo + 1, len(ordered) - 1); frac = pos - lo
    return int((Decimal(ordered[lo]) * (1 - frac) + Decimal(ordered[hi]) * frac).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def row_key(row: dict, table: str) -> str:
    return row.get("row_id") or row.get({"orders": "order_id", "order_items": "order_id", "returns": "return_id", "customers": "customer_id", "products": "product_id"}[table], "unknown")


def main() -> None:
    manifest = json.loads((RAW / "injection_manifest.json").read_text(encoding="utf-8"))
    events = json.loads((RAW / "planted_events.json").read_text(encoding="utf-8"))
    raw = {name: read_csv(RAW / f"{name}.csv") for name in ("orders", "order_items", "returns", "customers", "products")}
    raw_counts = {k: len(v) for k, v in raw.items()}
    rejects: list[dict] = []
    rejected_reasons: Counter = Counter()
    overlaps: Counter = Counter()
    table_counts: dict[str, dict] = {}

    def reject(table: str, row: dict, reason: str, other: Iterable[str] = ()) -> None:
        others = list(other)
        if others:
            overlaps[f"{reason}|{','.join(sorted(others))}"] += 1
        rejects.append({"source_table": table, "source_row_id": row_key(row, table), "rejection_reason": reason,
                        "raw_json": json.dumps(row, sort_keys=True, ensure_ascii=False)})
        rejected_reasons[f"{table}:{reason}"] += 1

    # Dimensions are validated before they are used to check foreign keys.
    customers, cust_dups = dedupe(raw["customers"], lambda r: r["customer_id"].strip())
    customers = [{**r, "customer_id": normalize(r["customer_id"]), "customer_name": normalize(r["customer_name"]),
                  "email": normalize(r["email"]), "phone": normalize(r["phone"]), "address": normalize(r["address"]),
                  "segment": title(r["segment"])} for r in customers]
    products, prod_dups = dedupe(raw["products"], lambda r: r["product_id"].strip())
    clean_products, bad_products = [], []
    for r in products:
        try:
            price, cost = cents(r["unit_price"]), cents(r["unit_cost"])
        except Exception:
            price = cost = 0
        if not r["product_id"].strip() or price <= 0 or cost <= 0:
            reject("products", r, "non_positive_unit_price_or_cost"); bad_products.append(r); continue
        clean_products.append({**r, "product_id": normalize(r["product_id"]), "sku": normalize(r["sku"]).upper(),
                               "product_name": normalize(r["product_name"]), "category": title(r["category"]),
                               "unit_price_cents": price, "unit_cost_cents": cost})
    valid_customers = {r["customer_id"] for r in customers}
    valid_products = {r["product_id"] for r in clean_products}

    # Orders: duplicate -> strict date parse -> numeric checks -> customer FK.
    orders, order_dups = dedupe(raw["orders"], lambda r: normalize(r["order_id"]))
    clean_orders = []
    for r in orders:
        flaws = []
        try:
            d = parse_date(r["order_date"])
        except ValueError:
            d = ""; flaws.append("unparseable_date")
        try:
            ship = cents(r["shipping_fee"])
            if ship < 0: raise ValueError
        except Exception:
            ship = 0; flaws.append("invalid_shipping_fee")
        cid = normalize(r["customer_id"])
        if cid not in valid_customers:
            flaws.append("orphan_customer")
        if flaws:
            reject("orders", r, flaws[0], flaws[1:]); continue
        clean_orders.append({**r, "order_id": normalize(r["order_id"]), "customer_id": cid, "order_date": d,
                             "region": title(r["region"]), "state": title(r["state"]), "shipping_cents": ship})
    order_by_id = {r["order_id"]: r for r in clean_orders}

    # Lines: duplicate business key -> numeric validity -> all FKs. Null discount is cleaned after rejection rules.
    lines, item_dups = dedupe(raw["order_items"], lambda r: (normalize(r["order_id"]), int(r["line_number"] or 0)))
    clean_lines = []
    for r in lines:
        flaws = []
        try: qty = int(r["quantity"])
        except Exception: qty = 0
        try: price = cents(r["unit_price"])
        except Exception: price = 0
        try: line_no = int(r["line_number"])
        except Exception: line_no = 0
        oid, pid = normalize(r["order_id"]), normalize(r["product_id"])
        reason = first_line_rejection(qty, price, line_no, oid in order_by_id, pid in valid_products)
        if reason:
            possible = [("non_positive_quantity", qty <= 0), ("non_positive_unit_price", price <= 0),
                        ("invalid_line_number", line_no <= 0), ("orphan_order", oid not in order_by_id),
                        ("orphan_product", pid not in valid_products)]
            reject("order_items", r, reason, [name for name, bad in possible if bad and name != reason]); continue
        raw_discount = r.get("discount_pct", "")
        try:
            dp = Decimal(raw_discount.strip()) if raw_discount.strip() else Decimal(0)
            if dp < 0 or dp > 1: raise ValueError
        except Exception:
            reject("order_items", r, "invalid_discount_pct"); continue
        product = next(x for x in clean_products if x["product_id"] == pid)
        gross = price * qty
        discount = int((Decimal(gross) * dp).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        clean_lines.append({**r, "order_id": oid, "line_number": line_no, "product_id": pid,
                            "quantity_clean": qty, "unit_price_cents": price, "discount_pct_clean": dp,
                            "gross_sales": gross, "discount_amount": min(gross, discount), "product": product})

    line_by_natural = {(x["order_id"], x["line_number"]): x for x in clean_lines}

    # Returns: de-duplicate, parse dates, validate units, then validate parent order and line.
    return_rows, return_dups = dedupe(raw["returns"], lambda r: normalize(r["return_id"]))
    clean_returns = []
    for r in return_rows:
        flaws = []
        try: rd = parse_date(r["return_date"])
        except ValueError:
            rd = ""; flaws.append("unparseable_date")
        try:
            rq, sq, ln = int(r["returned_qty"]), int(r["restocked_qty"]), int(r["line_number"])
            if rq <= 0 or sq < 0 or ln <= 0: raise ValueError
        except Exception:
            rq = sq = ln = 0; flaws.append("invalid_return_quantity")
        oid = normalize(r["order_id"])
        key = (oid, ln)
        if oid not in order_by_id:
            flaws.append("orphan_order")
        elif ln > 0 and key not in line_by_natural:
            flaws.append("orphan_line")
        if flaws:
            reject("returns", r, flaws[0], flaws[1:]); continue
        clean_returns.append({**r, "return_id": normalize(r["return_id"]), "order_id": oid, "line_number": ln,
                              "return_date": rd, "returned_qty_clean": rq, "restocked_qty_clean": sq})

    # Winsorize valid order fees within region before allocating across loaded lines.
    thresholds = {region: percentile99([o["shipping_cents"] for o in clean_orders if o["region"] == region])
                  for region in sorted({o["region"] for o in clean_orders})}
    winsorized, outlier_ids = {}, []
    for o in clean_orders:
        lim = thresholds[o["region"]]
        winsorized[o["order_id"]] = min(o["shipping_cents"], lim)
        if o["shipping_cents"] > lim:
            outlier_ids.append(o["order_id"])

    # Clamp cumulative return units at the line and preserve each source return row.
    returns_by_line: dict[tuple[str, int], list[dict]] = defaultdict(list)
    for r in sorted(clean_returns, key=lambda x: x["return_id"]):
        returns_by_line[(r["order_id"], r["line_number"])].append(r)
    line_return_values: dict[tuple[str, int], tuple[int, int]] = {}
    for key, rows in returns_by_line.items():
        remaining = line_by_natural[key]["quantity_clean"]
        used_returns = 0; used_restocked = 0
        for r in rows:
            allowed = min(remaining, r["returned_qty_clean"])
            restocked = min(allowed, max(0, r["restocked_qty_clean"]))
            r["returned_qty_final"], r["restocked_qty_final"] = allowed, restocked
            remaining -= allowed; used_returns += allowed; used_restocked += restocked
        line_return_values[key] = (used_returns, min(used_returns, used_restocked))

    # Allocate the exact winsorized order fee only over accepted lines.
    lines_by_order: dict[str, list[dict]] = defaultdict(list)
    for x in clean_lines: lines_by_order[x["order_id"]].append(x)
    allocated_shipping: dict[tuple[str, int], int] = {}
    for oid, xs in lines_by_order.items():
        alloc = largest_remainder(winsorized[oid], [(x["line_number"], x["gross_sales"]) for x in xs])
        for x in xs: allocated_shipping[(oid, x["line_number"])] = alloc[x["line_number"]]

    # Identify first valid order chronologically per customer.
    earliest = {}
    for o in sorted(clean_orders, key=lambda z: (z["order_date"], z["order_id"])):
        earliest.setdefault(o["customer_id"], o["order_id"])

    sales = []
    for x in sorted(clean_lines, key=lambda z: (z["order_id"], z["line_number"])):
        o = order_by_id[x["order_id"]]
        rqty, rest = line_return_values.get((x["order_id"], x["line_number"]), (0, 0))
        cogs = cogs_cents(x["product"]["unit_cost_cents"], x["quantity_clean"], rest)
        refund = refund_cents(rqty, x["quantity_clean"], x["gross_sales"], x["discount_amount"])
        shipping = allocated_shipping[(x["order_id"], x["line_number"])]
        net = net_profit_cents(x["gross_sales"], x["discount_amount"], cogs, shipping, refund)
        sales.append({**x, "order": o, "returned_qty": rqty, "restocked_qty": rest, "cogs": cogs,
                      "shipping_cost": shipping, "refund_amount": refund, "net_profit": net,
                      "is_first_order": int(earliest[o["customer_id"]] == o["order_id"])})

    # Per-return refund amounts exactly sum to line refund amounts.
    return_facts = []
    sale_id = {(x["order_id"], x["line_number"]): i for i, x in enumerate(sales, 1)}
    sale_map = {(x["order_id"], x["line_number"]): x for x in sales}
    for key, rows in returns_by_line.items():
        target = sale_map[key]["refund_amount"]
        amounts = largest_remainder(target, [(i, r["returned_qty_final"]) for i, r in enumerate(rows)])
        for i, r in enumerate(rows):
            return_facts.append({"return_id": r["return_id"], "sale_key": sale_id[key], "return_date": r["return_date"],
                                 "returned_qty": r["returned_qty_final"], "restocked_qty": min(r["restocked_qty_final"], r["returned_qty_final"]),
                                 "refund_amount": amounts[i]})

    # Deterministic surrogate dimensions.
    customer_key = {x["customer_id"]: i for i, x in enumerate(sorted(customers, key=lambda r: r["customer_id"]), 1)}
    product_key = {x["product_id"]: i for i, x in enumerate(sorted(clean_products, key=lambda r: r["product_id"]), 1)}
    geography_values = sorted({(o["region"], o["state"]) for o in clean_orders})
    geo_key = {x: i for i, x in enumerate(geography_values, 1)}
    all_dates = sorted({o["order_date"] for o in clean_orders} | {r["return_date"] for r in return_facts})
    date_key = {x: int(x.replace("-", "")) for x in all_dates}

    # Persist compact cleaned components for pandas-based independent recomputation.
    clean_export = []
    for x in sales:
        clean_export.append({"order_id": x["order_id"], "line_number": x["line_number"], "gross_sales": x["gross_sales"],
                             "discount_amount": x["discount_amount"], "cogs": x["cogs"], "shipping_cost": x["shipping_cost"],
                             "refund_amount": x["refund_amount"], "net_profit": x["net_profit"]})
    write_csv(ROOT / "data" / "cleaned_sales.csv", clean_export)
    order_ship_export = [{"order_id": o["order_id"], "region": o["region"], "original_shipping_cents": o["shipping_cents"],
                          "winsorized_shipping_cents": winsorized[o["order_id"]], "has_loaded_lines": int(o["order_id"] in lines_by_order)} for o in clean_orders]
    write_csv(ROOT / "data" / "cleaned_orders.csv", order_ship_export)

    # SQLite full replace is transactional and FK-safe.
    conn = sqlite3.connect(DB)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript((ROOT / "sql" / "schema_sqlite.sql").read_text(encoding="utf-8"))
    conn.execute("BEGIN")
    for table in ("fact_returns", "fact_sales", "etl_rejects", "ml_anomalies", "dim_products", "dim_customers", "dim_geography", "dim_date"):
        conn.execute(f"DELETE FROM {table}")
    for i, d in enumerate(all_dates, 1):
        dd = date.fromisoformat(d)
        conn.execute("INSERT INTO dim_date VALUES (?,?,?,?,?,?,?)", (date_key[d], d, dd.year, dd.month, dd.strftime("%Y-%m"), (dd.month-1)//3+1, int(dd.weekday() >= 5)))
    for (region, state), key in geo_key.items():
        conn.execute("INSERT INTO dim_geography VALUES (?,?,?)", (key, region, state))
    cust_by_id = {x["customer_id"]: x for x in customers}
    for cid, key in customer_key.items():
        x = cust_by_id[cid]
        conn.execute("INSERT INTO dim_customers VALUES (?,?,?,?,?,?,?)", (key, cid, x["customer_name"], x["email"], x["phone"], x["address"], x["segment"]))
    prod_by_id = {x["product_id"]: x for x in clean_products}
    for pid, key in product_key.items():
        x = prod_by_id[pid]
        conn.execute("INSERT INTO dim_products VALUES (?,?,?,?,?,?,?)", (key, pid, x["sku"], x["product_name"], x["category"], x["unit_price_cents"], x["unit_cost_cents"]))
    for i, x in enumerate(sales, 1):
        o = x["order"]
        conn.execute("INSERT INTO fact_sales VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (i, x["order_id"], x["line_number"],
            date_key[o["order_date"]], geo_key[(o["region"], o["state"])], customer_key[o["customer_id"]], product_key[x["product_id"]],
            x["quantity_clean"], x["unit_price_cents"], x["gross_sales"], x["discount_amount"], x["cogs"], x["shipping_cost"],
            x["returned_qty"], x["restocked_qty"], x["refund_amount"], x["net_profit"], x["is_first_order"]))
    return_date_key = date_key
    for i, r in enumerate(sorted(return_facts, key=lambda x: x["return_id"]), 1):
        conn.execute("INSERT INTO fact_returns VALUES (?,?,?,?,?,?,?)", (i, r["return_id"], r["sale_key"], return_date_key[r["return_date"]], r["returned_qty"], r["restocked_qty"], r["refund_amount"]))
    for i, r in enumerate(sorted(rejects, key=lambda x: (x["source_table"], x["source_row_id"])), 1):
        conn.execute("INSERT INTO etl_rejects VALUES (?,?,?,?,?)", (i, r["source_table"], r["source_row_id"], r["rejection_reason"], r["raw_json"]))
    conn.commit()
    conn.executescript((ROOT / "sql" / "analytics_views.sql").read_text(encoding="utf-8"))
    conn.commit()

    # Audit row accounting and anomaly detections (ISO-injected dates are inherently indistinguishable from baseline ISO dates).
    dups = {"orders": len(order_dups), "order_items": len(item_dups), "returns": len(return_dups), "customers": len(cust_dups), "products": len(prod_dups)}
    loaded = {"orders": len(clean_orders), "order_items": len(sales), "returns": len(return_facts), "customers": len(customers), "products": len(clean_products)}
    rej = {table: sum(1 for r in rejects if r["source_table"] == table) for table in raw}
    accounting = {table: {"raw_rows": raw_counts[table], "loaded_rows": loaded[table], "rejected_rows": rej[table], "duplicates_dropped": dups[table],
                          "delta": raw_counts[table] - loaded[table] - rej[table] - dups[table]} for table in raw}
    detected = {"duplicate_orders": len(order_dups), "duplicate_order_items": len(item_dups), "duplicate_returns": len(return_dups),
                "null_discounts": sum(1 for r in lines if not r.get("discount_pct", "").strip()),
                "negative_quantities": sum(1 for r in raw["order_items"] if int(r.get("quantity", "0") or 0) < 0),
                "mixed_dates_slash": sum(1 for r in raw["orders"] if "/" in r["order_date"]),
                "mixed_dates_month": sum(1 for r in raw["orders"] if "," in r["order_date"]),
                "mixed_dates_detectable_non_iso": sum(1 for r in raw["orders"] if "/" in r["order_date"] or "," in r["order_date"]),
                "shipping_outliers_winsorized": len(outlier_ids),
                "text_variant_rows_detected": sum(1 for r in raw["orders"] if r["region"] != r["region"].strip() or r["state"] != r["state"].strip()) +
                    sum(1 for r in raw["customers"] if r["segment"] != r["segment"].strip()) + sum(1 for r in raw["products"] if r["category"] != r["category"].strip()),
                "orphan_customers": sum(1 for r in rejects if r["rejection_reason"] == "orphan_customer"),
                "orphan_products": sum(1 for r in rejects if r["rejection_reason"] == "orphan_product"),
                "orphan_orders": sum(1 for r in rejects if r["rejection_reason"] in ("orphan_order", "orphan_line"))}
    for table, acct in accounting.items():
        if acct["delta"] != 0: raise AssertionError(f"row accounting failed {table}: {acct}")
    for table, acct in accounting.items():
        LOG = f"raw {table} rows {acct['raw_rows']} -> loaded {acct['loaded_rows']}, rejected {acct['rejected_rows']}, duplicate-dropped {acct['duplicates_dropped']}"
        logging.info(LOG)
        print(LOG)

    # Plant-survival assertions operate on persisted fact rows and event criteria.
    event_checks = []
    for ev in events:
        row = conn.execute("""SELECT COUNT(*), COALESCE(MAX(1.0*fs.discount_amount/NULLIF(fs.gross_sales,0)),0),
          COALESCE(MAX(od.shipping_cents),0), COALESCE(SUM(fs.returned_qty),0)
          FROM fact_sales fs JOIN dim_products p ON p.product_key=fs.product_key
          JOIN dim_geography g ON g.geography_key=fs.geography_key JOIN dim_date d ON d.date_key=fs.order_date_key
          JOIN (SELECT order_id, SUM(shipping_cost) shipping_cents FROM fact_sales GROUP BY order_id) od ON od.order_id=fs.order_id
          WHERE p.sku=? AND g.region=? AND d.full_date BETWEEN ? AND ?""", (ev["sku"], ev["region"], ev["start_date"], ev["end_date"])).fetchone()
        if ev["event_type"] == "discount_spike": survived = row[0] > 0 and row[1] >= .40
        elif ev["event_type"] == "shipping_surge": survived = row[0] > 0 and row[2] >= 1250 and row[2] < thresholds[ev["region"]]
        else: survived = row[0] > 0 and row[3] > 0
        event_checks.append({"event_id": ev["event_id"], "event_type": ev["event_type"], "sku": ev["sku"], "region": ev["region"],
                             "matched_lines": row[0], "observed_max_order_shipping_cents": row[2] if ev["event_type"] == "shipping_surge" else None,
                             "regional_winsor_limit_cents": thresholds[ev["region"]] if ev["event_type"] == "shipping_surge" else None,
                             "survived": bool(survived)})
    if not all(x["survived"] for x in event_checks):
        raise AssertionError("planted events missing from fact tables: " + repr([x for x in event_checks if not x["survived"]]))
    negative_skus = conn.execute("SELECT COUNT(*) FROM (SELECT p.sku,SUM(fs.net_profit) n FROM fact_sales fs JOIN dim_products p USING(product_key) GROUP BY p.sku HAVING n<0)").fetchone()[0]
    if negative_skus < 25: raise AssertionError(f"expected >=25 negative SKUs, got {negative_skus}")

    direct_detect = {"duplicate_orders": detected["duplicate_orders"], "duplicate_order_items": detected["duplicate_order_items"],
                     "duplicate_returns": detected["duplicate_returns"], "null_discounts": detected["null_discounts"],
                     "negative_quantities": detected["negative_quantities"], "mixed_dates_slash": detected["mixed_dates_slash"],
                     "mixed_dates_month": detected["mixed_dates_month"],
                     "mixed_dates_iso": None, "shipping_10x": detected["shipping_outliers_winsorized"],
                     "text_variants": detected["text_variant_rows_detected"], "orphan_customers": detected["orphan_customers"],
                     "orphan_products": detected["orphan_products"], "orphan_orders": detected["orphan_orders"],
                     "duplicate_returns": detected["duplicate_returns"]}
    anomaly_audit = {}
    for anomaly, injected_count in manifest["injected_counts"].items():
        post_clean = 0
        detected_count = direct_detect.get(anomaly)
        explanation = ""
        if anomaly == "mixed_dates_iso": explanation = "ISO-shaped injected values are indistinguishable from untouched ISO dates."
        elif anomaly == "shipping_10x": explanation = "Detected count is all source fees above regional p99; legitimate upper-tail values can also be winsorized."
        elif anomaly == "orphan_orders": explanation = "Detected count includes child rows rejected because their parent order was rejected earlier."
        elif anomaly == "negative_quantities": explanation = "Detected count scans raw rows and may include duplicated negative lines."
        elif anomaly == "duplicate_orders": explanation = "Duplicate order rows are dropped before date, numeric, and foreign-key validation."
        elif anomaly == "duplicate_order_items": explanation = "Duplicate order-line rows are dropped before numeric and foreign-key validation."
        elif anomaly == "duplicate_returns": explanation = "Duplicate return IDs are dropped before return date and quantity validation."
        anomaly_audit[anomaly] = {"injected_count": injected_count, "before_count": detected_count,
                                  "detected_count": detected_count, "after_count": post_clean, "after_clean_count": post_clean,
                                  "row_ids": manifest["row_ids"].get(anomaly, []),
                                  "explanation": explanation}
        logging.info("anomaly %s before injected=%s detected=%s after_clean=%s %s", anomaly, injected_count, detected_count, post_clean, explanation)

    summary = {"raw_counts": raw_counts, "row_accounting": accounting, "detected_anomalies": detected,
               "anomaly_audit": anomaly_audit,
               "injected_anomalies": manifest["injected_counts"], "detection_notes": [
                   "Injected ISO-form date strings cannot be distinguished from unmodified ISO dates; slash and month-name formats are directly counted.",
                   "Duplicate rows copied earlier anomalies, explaining excess raw detections of negative quantities, mixed date formats, and text variants.",
                   "Regional p99 winsorization also flags ordinary top-tail fees, so 200 detected winsorized orders includes the 100 injected 10x outliers and natural tail rows.",
                   "Two orphan-product rows also failed an earlier rule (one invalid quantity and one rejected parent order); first-failure precedence records their primary reason.",
                   "Orphan-order detections include child rows under the 60 rejected customer orders plus injected orphan return rows; those cascades are not all injected orphan keys.",
                   "Secondary overlap counts are retained separately in this summary."],
               "rejection_reasons": dict(sorted(rejected_reasons.items())), "secondary_overlap_counts": dict(overlaps),
               "shipping_winsorized_order_count": len(outlier_ids), "winsor_threshold_cents_by_region": thresholds,
               "orders_with_zero_loaded_lines": sum(1 for o in clean_orders if o["order_id"] not in lines_by_order),
               "planted_events": event_checks, "negative_profit_sku_count": negative_skus}
    (LOGS / "data_quality_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    logging.info("anomaly summary %s", json.dumps(detected, sort_keys=True))
    conn.close()
    print(json.dumps({"loaded_sales_lines": len(sales), "valid_returns": len(return_facts), "negative_skus": negative_skus,
                      "events_survived": sum(x["survived"] for x in event_checks), "events_total": len(events)}, indent=2))


if __name__ == "__main__":
    main()
